# -*- coding: utf-8 -*-
"""本地数据加载层：只读 data/ 目录下的 JSON，不联网。

data/ 里的文件由项目根目录的 tencent_week.py 生成：
  {symbol}_daily_{start}_{end}.json   日线（开高低收量、涨跌幅）
  {symbol}_daily_basic_{date}.json    最新快照（PE/PB/市值/换手/量比）
"""
import glob
import json
import os

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
MIN_BARS = 70      # 少于这个根数算不出 MA60/MACD，优先挑长样本


class DataMissing(Exception):
    pass


def _read(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def norm_symbol(code):
    c = str(code).strip().lower().replace(" ", "")
    if c.startswith(("sh", "sz", "bj")):
        return c[:2], c[2:]
    digits = "".join(ch for ch in c if ch.isdigit())
    if len(digits) != 6:
        raise DataMissing(f"股票代码无法识别: {code}")
    if digits.startswith(("60", "68", "90", "11", "13", "50", "51")):
        return "sh", digits
    if digits.startswith(("00", "30", "20", "15", "16", "18")):
        return "sz", digits
    if digits.startswith(("4", "8", "920")):
        return "bj", digits
    raise DataMissing(f"股票代码无法识别: {code}")


def board_of(cd):
    if cd.startswith(("688", "689")):
        return "科创板"
    if cd.startswith(("300", "301", "302")):
        return "创业板"
    if cd.startswith(("4", "8")) or cd.startswith("920"):
        return "北交所"
    return "主板"


def pick_daily(symbol):
    """挑出这个标的该用的那份日线。

    择优顺序（防止刷新后仍读到旧数据）：
      1. 样本够 MIN_BARS 的优先（5 根的新窗口不能顶掉 320 根的历史）；
      2. 最后一根日线更新的优先；
      3. 条数多的优先；
      4. 同分时 _daily_adj_（涨跌幅不复权、指标前复权）优先于旧格式 _daily_。
    """
    cands = []
    for idx, pat in enumerate((f"{symbol}_daily_adj_*.json", f"{symbol}_daily_2*.json")):
        for p in sorted(glob.glob(os.path.join(DATA_DIR, pat))):
            try:
                rows = _read(p)
            except Exception:  # noqa: BLE001
                continue
            if not rows:
                continue
            last = str(rows[-1].get("日期") or "")
            cands.append((len(rows) >= MIN_BARS, last, len(rows), idx == 0, p, rows))
    if not cands:
        raise DataMissing(f"data/ 下找不到 {symbol} 的日线，先运行 fetch_data.py / refresh.py")
    ok, _last, _n, is_adj, path, rows = max(cands, key=lambda c: c[:4])
    return path, rows, is_adj


def load_daily(symbol):
    """优先读 _daily_adj_（口径已修正：涨跌幅不复权、指标前复权），
    否则退回旧的 _daily_（腾讯原始）。按 pick_daily 的规则择优。"""
    path, rows, is_adj = pick_daily(symbol)
    bars = []
    for r in rows:
        try:
            bar = {
                "date": r["日期"],
                "open": float(r["开盘"]),
                "close": float(r["收盘"]),
                "high": float(r["最高"]),
                "low": float(r["最低"]),
                "volume": float(r["成交量(手)"]),
                "pct": r.get("涨跌幅(%)"),
            }
            if is_adj:
                bar["raw_close"] = r.get("不复权收盘")
                bar["status"] = r.get("涨跌停")
            bars.append(bar)
        except (KeyError, TypeError, ValueError):
            continue
    bars.sort(key=lambda x: x["date"])
    return path, bars, is_adj


def load_basic(symbol):
    paths = sorted(glob.glob(os.path.join(DATA_DIR, f"{symbol}_daily_basic_*.json")))
    if not paths:
        raise DataMissing(f"data/ 下找不到 {symbol}_daily_basic_*.json")
    path = paths[-1]
    raw = _read(path)
    ex, cd = symbol[:2], symbol[2:]
    q = {
        "symbol": symbol,
        "code": str(raw.get("代码") or cd),
        "name": raw.get("名称") or "",
        "price": _f(raw.get("最新价")),
        "prev_close": _f(raw.get("昨收")),
        "pct": _f(raw.get("涨跌幅(%)")),
        "volume_hand": _f(raw.get("成交量(手)")),
        "amount_wan": _f(raw.get("成交额(万元)")),
        "turnover": _f(raw.get("换手率(%)")),
        "pe_ttm": _f(raw.get("市盈率(TTM)")),
        "amplitude": _f(raw.get("振幅(%)")),
        "float_cap": _f(raw.get("流通市值(亿元)")),
        "total_cap": _f(raw.get("总市值(亿元)")),
        "pb": _f(raw.get("市净率")),
        "volume_ratio": _f(raw.get("量比")),
        "board": board_of(q_code(raw, cd)),
        "source": os.path.basename(path),
        "fields_available": sorted(raw.keys()),
    }
    q["limit_pct"] = 20.0 if q["board"] in ("科创板", "创业板") else (30.0 if q["board"] == "北交所" else 10.0)
    pc = q.get("prev_close")
    if pc:
        q["limit_up"] = round(pc * (1 + q["limit_pct"] / 100), 2)
        q["limit_down"] = round(pc * (1 - q["limit_pct"] / 100), 2)
    else:
        q["limit_up"] = q["limit_down"] = None
    return path, q


def q_code(raw, default):
    return str(raw.get("代码") or default)


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def load_fundamentals(symbol):
    """读 fetch_data.py 产出的 {sym}_fundamentals.json；没有则返回 None"""
    p = os.path.join(DATA_DIR, f"{symbol}_fundamentals.json")
    if not os.path.exists(p):
        return None
    try:
        return _read(p)
    except Exception:  # noqa: BLE001
        return None


def load_all(code):
    ex, cd = norm_symbol(code)
    symbol = ex + cd
    p1, bars, is_adj = load_daily(symbol)
    p2, quote = load_basic(symbol)
    fund = load_fundamentals(symbol)
    return {
        "symbol": symbol,
        "quote": quote,
        "kline": bars,
        "fundamentals": fund,
        "is_adjusted": is_adj,
        "files": {
            "daily": os.path.basename(p1),
            "basic": os.path.basename(p2),
            "fundamentals": os.path.basename(f"{symbol}_fundamentals.json") if fund else None,
        },
        "range": (bars[0]["date"], bars[-1]["date"]) if bars else (None, None),
    }
