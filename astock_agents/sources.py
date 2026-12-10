# -*- coding: utf-8 -*-
"""数据源层（联网）：腾讯行情/K线 + 东财 F10 财务与估值。

口径约定（重要）
----------------
* **涨跌幅、涨跌停校验一律用不复权价**——交易所的涨跌停是按不复权价算的，
  用前复权价算涨跌幅会在除权日与复权舍入处产生假跳空（实测 601857 涨停日被算成 +10.53%）。
* **技术指标一律用前复权价**——保证均线、MACD 跨除权日连续。
两份序列同源同日期，一起返回，由 fetch_data.py 落盘。
"""
import json
import time
import urllib.parse
import urllib.request

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")


class SourceError(Exception):
    pass


def _get(url, encoding="utf-8", retries=3, timeout=25):
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": UA, "Referer": "https://finance.sina.com.cn"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode(encoding, errors="replace")
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(0.6 * (i + 1))
    raise SourceError(f"请求失败 {url[:80]}：{last}")


def norm(symbol):
    s = str(symbol).strip().lower().replace(" ", "")
    if s.startswith(("sh", "sz", "bj")):
        return s[:2], s[2:]
    digits = "".join(c for c in s if c.isdigit())
    if len(digits) != 6:
        raise SourceError(f"代码无法识别：{symbol}")
    if digits.startswith(("60", "68", "90", "11", "13", "50", "51")):
        return "sh", digits
    if digits.startswith(("00", "30", "20", "15", "16", "18")):
        return "sz", digits
    if digits.startswith(("4", "8", "920")):
        return "bj", digits
    raise SourceError(f"代码无法识别：{symbol}")


# ---------------------------------------------------------------- K 线（不复权 + 前复权）
# web.ifzq 的 CDN 节点在请求多时会直接返 501，同一套接口在 ifzq.gtimg.cn 上仍可用，做主备切换。
KLINE_HOSTS = ("web.ifzq.gtimg.cn", "ifzq.gtimg.cn")
QUOTE_HOSTS = ("qt.gtimg.cn", "web.sqt.gtimg.cn")
_KLINE_ORDER = list(KLINE_HOSTS)      # 记住上一只成功的主机，下一只直接用它
_QUOTE_ORDER = list(QUOTE_HOSTS)


def _promote(order, host):
    """把成功的主机提到最前，避免每只股票都先撞一遍被限流的主源。"""
    try:
        order.remove(host)
        order.insert(0, host)
    except ValueError:
        pass


def _kline_rows(sym, days, fq):
    last = None
    for i, host in enumerate(list(_KLINE_ORDER)):
        url = (f"https://{host}/appstock/app/fqkline/get?"
               f"param={sym},day,,,{days},{fq}")
        try:
            # 主源被限流时别在它身上耗 3 次重试，留给备用源
            d = json.loads(_get(url, retries=2 if i == len(_KLINE_ORDER) - 1 else 1))
            node = (d.get("data") or {}).get(sym) or {}
            rows = node.get(fq + "day") or node.get("day") or []
            if rows:
                _promote(_KLINE_ORDER, host)
                return rows
            last = SourceError(f"{host} 返回空 K 线")
        except Exception as e:  # noqa: BLE001
            last = e
            continue
    raise SourceError(f"{sym} K 线获取失败（主备源都不可用）：{last}")


def kline_pair(symbol, days=320):
    ex, cd = norm(symbol)
    sym = ex + cd
    out = {"raw": _kline_rows(sym, days, ""), "qfq": _kline_rows(sym, days, "qfq")}
    raw = {r[0]: [float(x) for x in r[1:6]] for r in out["raw"]}
    qfq = {r[0]: [float(x) for x in r[1:6]] for r in out["qfq"]}
    dates = sorted(set(raw) & set(qfq))
    if len(dates) < 70:
        raise SourceError(f"{symbol} 重叠日线不足（{len(dates)}）")
    return dates, raw, qfq


# ---------------------------------------------------------------- 实时/最新快照
Q_IDX = {"name": 1, "code": 2, "price": 3, "prev_close": 4, "open": 5, "volume_hand": 6,
         "time": 30, "change": 31, "pct": 32, "high": 33, "low": 34, "amount_wan": 37,
         "turnover": 38, "pe_ttm": 39, "amplitude": 43, "float_cap": 44, "total_cap": 45,
         "pb": 46, "limit_up": 47, "limit_down": 48, "volume_ratio": 49}


def quote(symbol):
    ex, cd = norm(symbol)
    last = None
    txt = None
    for i, host in enumerate(list(_QUOTE_ORDER)):
        try:
            txt = _get(f"https://{host}/q={ex}{cd}", encoding="gbk",
                       retries=2 if i == len(_QUOTE_ORDER) - 1 else 1)
            if '="' in txt and len(txt) > 60:
                _promote(_QUOTE_ORDER, host)
                break
            last = SourceError(f"{host} 返回空行情")
            txt = None
        except Exception as e:  # noqa: BLE001
            last = e
            txt = None
    if not txt:
        raise SourceError(f"行情获取失败（主备源都不可用）：{last}")
    body = txt.split('="', 1)[1].rsplit('"', 1)[0]
    f = body.split("~")
    if len(f) < 50:
        raise SourceError(f"行情字段异常：{symbol}")
    q = {}
    for k, i in Q_IDX.items():
        v = f[i]
        if k in ("name", "code", "time"):
            q[k] = v
        else:
            try:
                q[k] = float(v)
            except ValueError:
                q[k] = None
    q["symbol"] = ex + cd
    return q


# ---------------------------------------------------------------- 财务指标（东财 F10）
FUND_FIELDS = {
    "报告期": "REPORT_DATE_NAME",
    "EPS": "EPSJB", "BPS": "BPS",
    "ROE加权%": "ROEJQ", "ROIC%": "ROIC",
    "毛利率%": "XSMLL", "净利率%": "XSJLL", "总资产报酬率%": "ZZCJLL",
    "营收同比%": "TOTALOPERATEREVETZ", "净利同比%": "PARENTNETPROFITTZ",
    "扣非净利同比%": "KCFJCXSYJLRTZ",
    "经营现金流/净利润": "NCO_NETPROFIT", "经营现金流/营收": "JYXJLYYSR",
    "资产负债率%": "ZCFZL", "流动比率": "LD", "速动比率": "SD", "产权比率": "QYCS",
    "每股经营现金流": "MGJYXJJE", "每股净资产": "BPS",
    "总资产": "TOTAL_ASSETS_PK", "营业收入": "TOTALOPERATEREVE",
    "归母净利润": "PARENTNETPROFIT", "经营现金流": "NETCASH_OPERATE_PK",
    "存货周转天数": "CHZZTS", "应收周转天数": "YSZKZZTS",
    "员工数": "STAFF_NUM", "研发费用": "RDEXPEND",
}


def fundamentals(symbol, periods=6):
    ex, cd = norm(symbol)
    secucode = f"{cd}.{ex.upper()}"
    flt = urllib.parse.quote(f'(SECUCODE="{secucode}")')
    url = ("https://datacenter-web.eastmoney.com/api/data/v1/get?"
           "reportName=RPT_F10_FINANCE_MAINFINADATA&columns=ALL"
           f"&filter={flt}&pageSize={periods}&pageNumber=1"
           "&sortColumns=REPORT_DATE&sortTypes=-1&source=HSF10&client=PC")
    d = json.loads(_get(url))
    if not d.get("success") or not d.get("result"):
        raise SourceError(f"财务数据缺失：{symbol} {d.get('message')}")
    rows = d["result"]["data"]
    hist = []
    for r in rows:
        item = {"报告期": r.get("REPORT_DATE_NAME"), "报告日": str(r.get("REPORT_DATE"))[:10]}
        for label, col in FUND_FIELDS.items():
            v = r.get(col)
            if isinstance(v, (int, float)):
                item[label] = round(float(v), 4)
            else:
                item[label] = v
        hist.append(item)
    return hist


# ---------------------------------------------------------------- 估值历史与同业
def valuation_history(symbol, pages=2):
    ex, cd = norm(symbol)
    flt = urllib.parse.quote(f'(SECURITY_CODE="{cd}")')
    out, board = [], None
    for page in range(1, pages + 1):
        url = ("https://datacenter-web.eastmoney.com/api/data/v1/get?"
               "reportName=RPT_VALUEANALYSIS_DET"
               "&columns=TRADE_DATE,PE_TTM,PB_MRQ,PS_TTM,BOARD_CODE,BOARD_NAME"
               f"&filter={flt}&pageSize=800&pageNumber={page}"
               "&sortColumns=TRADE_DATE&sortTypes=-1&source=HSF10&client=PC")
        d = json.loads(_get(url))
        res = d.get("result") or {}
        rows = res.get("data") or []
        if not rows:
            break
        if board is None:
            board = (rows[0].get("BOARD_CODE"), rows[0].get("BOARD_NAME"))
        for r in rows:
            try:
                out.append({"date": str(r["TRADE_DATE"])[:10],
                            "pe": float(r["PE_TTM"]) if r.get("PE_TTM") is not None else None,
                            "pb": float(r["PB_MRQ"]) if r.get("PB_MRQ") is not None else None})
            except (TypeError, ValueError):
                continue
        if page >= (res.get("pages") or 1):
            break
    out.sort(key=lambda x: x["date"])
    return out, board


def peers(board_code, limit=300):
    flt = urllib.parse.quote(f'(BOARD_CODE="{board_code}")')
    url = ("https://datacenter-web.eastmoney.com/api/data/v1/get?"
           "reportName=RPT_VALUEANALYSIS_DET"
           "&columns=SECURITY_CODE,SECURITY_NAME_ABBR,TOTAL_MARKET_CAP,PE_TTM,PB_MRQ,TRADE_DATE"
           f"&filter={flt}&pageSize={limit}&pageNumber=1"
           "&sortColumns=TRADE_DATE&sortTypes=-1&source=HSF10&client=PC")
    d = json.loads(_get(url))
    rows = (d.get("result") or {}).get("data") or []
    if not rows:
        return [], None
    latest = max(str(r["TRADE_DATE"])[:10] for r in rows)
    keep = [{"code": r["SECURITY_CODE"], "name": r.get("SECURITY_NAME_ABBR"),
             "cap": r.get("TOTAL_MARKET_CAP"), "pe": r.get("PE_TTM"), "pb": r.get("PB_MRQ")}
            for r in rows if str(r["TRADE_DATE"])[:10] == latest]
    return keep, latest


def board_of(symbol):
    """所属申万二级板块（东财 F10 口径）"""
    _, board = valuation_history(symbol, pages=1)
    return board
