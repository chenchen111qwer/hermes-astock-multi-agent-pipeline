# -*- coding: utf-8 -*-
"""投研数据刷新编排层（不新增任何取数逻辑）。

所有联网请求一律调用 `fetch_data.py` 里已有的 build_daily / build_basic / build_fund，
保证刷新出来的数据与服务端分析口径完全一致（涨跌幅不复权、技术指标前复权）。
本模块只做四件事：

1. 读 `watchlist.json` 决定抓哪些标的、窗口多长、多久刷一次；
2. 串行调用 fetch_data，逐只汇总成功/失败与耗时；
3. 抓成功后把同标的的旧日线移到 `data/archive/`（不删除，可回滚）；
4. 提供数据新鲜度探测（最后一根日线、快照日期、财务抓取时间）。

用法（一般不直接用，由 server.py 调用）：
    python astock_agents/refresh.py --symbols 601857,600519
"""
import argparse
import glob
import json
import os
import shutil
import sys
import time
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import fetch_data as F          # noqa: E402  取数逻辑全部复用这里

DATA_DIR = F.DATA_DIR
ROOT = os.path.dirname(HERE)
CONFIG_PATH = os.path.join(ROOT, "watchlist.json")
ARCHIVE_DIR = os.path.join(DATA_DIR, "archive")

DEFAULTS = {
    "symbols": [],
    "days": 320,
    "refresh_minutes": 30,
    "archive_old": False,
}


# ------------------------------------------------------------------ 配置
def load_config(path=None):
    cfg = dict(DEFAULTS)
    p = path or CONFIG_PATH
    if os.path.exists(p):
        try:
            with open(p, "r", encoding="utf-8") as f:
                cfg.update(json.load(f) or {})
        except Exception as e:  # noqa: BLE001
            print(f"[watchlist] 读取失败，用默认值：{e}")
    cfg["symbols"] = [str(s).strip().lower() for s in (cfg.get("symbols") or []) if str(s).strip()]
    return cfg


# ------------------------------------------------------------------ 新鲜度
def _daily_span(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            rows = json.load(f)
        return (rows[-1].get("日期"), len(rows)) if rows else (None, 0)
    except Exception:  # noqa: BLE001
        return None, 0


def freshness(symbol):
    """这个标的本地数据到底新到哪天——页面和启动横幅都用它。"""
    out = {"symbol": symbol, "bar_last": None, "bars": 0,
           "basic_date": None, "basic_time": None, "price": None,
           "fund_at": None}
    best = (None, 0)
    for pat in (f"{symbol}_daily_adj_*.json", f"{symbol}_daily_2*.json"):
        for p in glob.glob(os.path.join(DATA_DIR, pat)):
            last, n = _daily_span(p)
            if last and (best[0] is None or last > best[0] or (last == best[0] and n > best[1])):
                best = (last, n)
    out["bar_last"], out["bars"] = best

    basics = sorted(glob.glob(os.path.join(DATA_DIR, f"{symbol}_daily_basic_*.json")))
    if basics:
        try:
            with open(basics[-1], "r", encoding="utf-8") as f:
                b = json.load(f)
            out["basic_date"] = basics[-1].rsplit("_", 1)[-1].replace(".json", "")
            out["basic_time"] = b.get("快照时间")
            out["price"] = b.get("最新价")
        except Exception:  # noqa: BLE001
            pass

    fp = os.path.join(DATA_DIR, f"{symbol}_fundamentals.json")
    if os.path.exists(fp):
        try:
            with open(fp, "r", encoding="utf-8") as f:
                out["fund_at"] = (json.load(f) or {}).get("fetched_at")
        except Exception:  # noqa: BLE001
            pass
    return out


# ------------------------------------------------------------------ 归档
def archive_old_daily(symbol, keep_path):
    """把同标的比 keep_path 更旧的日线挪到 data/archive/，只移动不删除。"""
    keep_last, _ = _daily_span(keep_path)
    if not keep_last:
        return []
    moved = []
    for pat in (f"{symbol}_daily_adj_*.json", f"{symbol}_daily_2*.json"):
        for p in glob.glob(os.path.join(DATA_DIR, pat)):
            if os.path.abspath(p) == os.path.abspath(keep_path):
                continue
            last, _ = _daily_span(p)
            if last and last <= keep_last:
                os.makedirs(ARCHIVE_DIR, exist_ok=True)
                dst = os.path.join(ARCHIVE_DIR, os.path.basename(p))
                try:
                    shutil.move(p, dst)
                    moved.append(os.path.basename(p))
                except OSError:
                    pass
    return moved


# ------------------------------------------------------------------ 单只 / 全量
def refresh_symbol(symbol, days=320, with_fund=True, archive=False):
    """抓一只：日线 + 快照 (+ 财务/估值)。异常不抛出，写进 error 让上层汇总。"""
    t0 = time.time()
    out = {"symbol": symbol, "ok": False, "error": None, "archived": []}
    try:
        p1, rows, lim = F.build_daily(symbol, int(days))
        p2, basic = F.build_basic(symbol)
        out.update({
            "ok": True,
            "name": basic.get("名称") or "",
            "price": basic.get("最新价"),
            "pct": basic.get("涨跌幅(%)"),
            "bars": len(rows),
            "last_date": rows[-1]["日期"] if rows else None,
            "limit_pct": lim,
            "files": {"daily": os.path.basename(p1), "basic": os.path.basename(p2)},
        })
        out["archived"] = archive_old_daily(symbol, p1) if archive else []
        if with_fund:
            p3, fund = F.build_fund(symbol)
            v = fund.get("valuation") or {}
            out["fund"] = {
                "ok": True,
                "file": os.path.basename(p3),
                "report": (fund.get("latest") or {}).get("报告期"),
                "pe_pct": v.get("pe_pct"),
                "pb_pct": v.get("pb_pct"),
                "peers": len(fund.get("peers") or []),
            }
    except Exception as e:  # noqa: BLE001  —— 单只失败不能拖垮整轮
        out["error"] = f"{type(e).__name__}: {e}"
    out["seconds"] = round(time.time() - t0, 1)
    return out


def _looks_like_source_block(err):
    """数据源整段不可用（限流/被封/网关 501）——这种错误换下一只也是白费，直接收工。"""
    if not err:
        return False
    return any(k in err for k in ("请求失败", "HTTP Error", "501", "SourceError", "timed out"))


def refresh_all(symbols, days=320, with_fund=True, on_progress=None, archive=False):
    """逐只刷新，on_progress(i, total, result) 每只回调一次（给页面看进度）。

    第一只就整段失败（数据源被限流/封禁）时提前结束，别连着打 6 轮把封禁做重。
    """
    results = []
    total = len(symbols)
    aborted = False
    for i, sym in enumerate(symbols, 1):
        if aborted:
            r = {"symbol": sym, "ok": False, "seconds": 0,
                 "error": "跳过：数据源异常，本轮提前结束"}
        else:
            r = refresh_symbol(sym, days, with_fund, archive=archive)
        results.append(r)
        if on_progress:
            try:
                on_progress(i, total, r)
            except Exception:  # noqa: BLE001
                pass
        if (not r["ok"] and not any(x["ok"] for x in results)
                and _looks_like_source_block(r.get("error"))):
            aborted = True
        time.sleep(0.3)
    return results


# ------------------------------------------------------------------ 交易时段
def market_open(now=None):
    """粗判 A 股交易时段：工作日 09:10–15:10（含集合竞价与收盘后的数据落地）。"""
    now = now or datetime.now()
    if now.weekday() >= 5:
        return False
    hm = now.hour * 100 + now.minute
    return 910 <= hm <= 1510


def main():
    ap = argparse.ArgumentParser(description="按 watchlist.json 刷新本地行情/财务数据")
    ap.add_argument("--symbols", help="逗号分隔；不给就读 watchlist.json")
    ap.add_argument("--days", type=int, default=None)
    ap.add_argument("--skip-fund", action="store_true")
    ap.add_argument("--prune", action="store_true", help="抓完把同标的更旧的日线移到 data/archive/")
    args = ap.parse_args()

    cfg = load_config()
    symbols = ([s.strip() for s in args.symbols.split(",") if s.strip()]
               if args.symbols else cfg["symbols"])
    if not symbols:
        print("watchlist.json 里没有标的，或没传 --symbols。")
        return 2
    days = args.days or cfg["days"]
    results = refresh_all(symbols, days, not args.skip_fund, archive=args.prune)
    for r in results:
        if r["ok"]:
            print(f"  {r['name']}({r['symbol']})  {r['bars']} 根  至 {r['last_date']}  "
                  f"快照 {r['price']}  {r['seconds']}s"
                  + (f"  PE分位 {r['fund'].get('pe_pct')}%" if r.get("fund") else ""))
        else:
            print(f"  [失败] {r['symbol']}: {r['error']}")
    bad = [r for r in results if not r["ok"]]
    print(f"\n完成：成功 {len(results) - len(bad)}，失败 {len(bad)}")
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
