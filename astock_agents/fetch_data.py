# -*- coding: utf-8 -*-
"""取数并落盘到 data/（口径已修正）。

用法：
    python astock_agents/fetch_data.py --symbols 601857,600519,600036
    python astock_agents/fetch_data.py --symbols 601857 --days 320
    python astock_agents/fetch_data.py --symbols 601857 --skip-fund

产出（每只股票 3 个文件）：
    {sym}_daily_adj_{start}_{end}.json   行情：前复权 OHLCV + 不复权涨跌幅
    {sym}_daily_basic_{date}.json        快照：PE/PB/市值/换手/涨跌停价
    {sym}_fundamentals.json              财务：ROE/净利率/现金流/负债率/增速 + 估值分位 + 同业

口径：
    涨跌幅用不复权价算（交易所口径），技术指标用前复权价（跨除权连续）。
"""
import argparse
import json
import os
import sys
import time
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import sources as S          # noqa: E402

DATA_DIR = os.path.join(os.path.dirname(HERE), "data")


def _limit_prices(prev_close, board_pct):
    """涨停/跌停价（按交易所规则取两位小数）"""
    if not prev_close:
        return None, None
    return (round(prev_close * (1 + board_pct / 100), 2),
            round(prev_close * (1 - board_pct / 100), 2))


def _board_pct(cd):
    if cd.startswith(("688", "689")):
        return 20.0
    if cd.startswith(("300", "301", "302")):
        return 20.0
    if cd.startswith(("4", "8")) or cd.startswith("920"):
        return 30.0
    return 10.0


def build_daily(symbol, days=320):
    ex, cd = S.norm(symbol)
    dates, raw, qfq = S.kline_pair(symbol, days)
    lim = _board_pct(cd)
    rows = []
    for i, d in enumerate(dates):
        o, c, h, l, v = qfq[d]              # 前复权：给指标用
        rc = raw[d][1]                       # 不复权收盘：给涨跌幅/涨跌停用
        pct = None
        flag = None
        if i > 0:
            pc = raw[dates[i - 1]][1]
            pct = round((rc / pc - 1) * 100, 2)
            up, dn = _limit_prices(pc, lim)
            if up and abs(rc - up) < 0.011:
                flag = "涨停"
            elif dn and abs(rc - dn) < 0.011:
                flag = "跌停"
        rows.append({"日期": d, "开盘": round(o, 3), "最高": round(h, 3),
                     "最低": round(l, 3), "收盘": round(c, 3),
                     "成交量(手)": v, "涨跌幅(%)": pct,
                     "不复权收盘": rc, "涨跌停": flag})
    fname = f"{ex}{cd}_daily_adj_{dates[0].replace('-', '')}_{dates[-1].replace('-', '')}.json"
    path = os.path.join(DATA_DIR, fname)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=1)
    return path, rows, lim


def build_basic(symbol):
    ex, cd = S.norm(symbol)
    q = S.quote(symbol)
    lim = _board_pct(cd)
    up, dn = _limit_prices(q.get("prev_close"), lim)
    date = datetime.now().strftime("%Y%m%d")
    obj = {
        "名称": q.get("name"), "代码": q.get("code"),
        "最新价": q.get("price"), "昨收": q.get("prev_close"),
        "涨跌幅(%)": q.get("pct"), "成交量(手)": q.get("volume_hand"),
        "成交额(万元)": q.get("amount_wan"), "换手率(%)": q.get("turnover"),
        "市盈率(TTM)": q.get("pe_ttm"), "振幅(%)": q.get("amplitude"),
        "流通市值(亿元)": q.get("float_cap"), "总市值(亿元)": q.get("total_cap"),
        "市净率": q.get("pb"), "量比": q.get("volume_ratio"),
        "涨停价": up, "跌停价": dn, "快照时间": q.get("time"),
    }
    path = os.path.join(DATA_DIR, f"{ex}{cd}_daily_basic_{date}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    return path, obj


def _percentile(vals, v):
    vals = [x for x in vals if isinstance(x, (int, float)) and x > 0]
    if len(vals) < 120 or v is None:
        return None
    return round(sum(1 for x in vals if x < v) / len(vals) * 100, 1)


def build_fund(symbol):
    ex, cd = S.norm(symbol)
    hist = S.fundamentals(symbol, periods=8)
    val, board = S.valuation_history(symbol, pages=2)
    peers, peers_date = ([], None)
    if board and board[0]:
        try:
            peers, peers_date = S.peers(board[0])
        except S.SourceError:
            peers = []
    pe = hist[0].get("ROE加权%")
    cur_pe = None
    for r in reversed(val):
        if r.get("pe") is not None:
            cur_pe = r["pe"]
            break
    cur_pb = None
    for r in reversed(val):
        if r.get("pb") is not None:
            cur_pb = r["pb"]
            break
    obj = {
        "symbol": ex + cd,
        "fetched_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "board_code": board[0] if board else None,
        "board_name": board[1] if board else None,
        "latest": hist[0] if hist else {},
        "history": hist,
        "valuation": {
            "pe_ttm": cur_pe, "pb_mrq": cur_pb,
            "pe_pct": _percentile([r.get("pe") for r in val], cur_pe),
            "pb_pct": _percentile([r.get("pb") for r in val], cur_pb),
            "sample_days": len(val),
            "span": [val[0]["date"], val[-1]["date"]] if val else None,
        },
        "peers": peers[:200],
        "peers_date": peers_date,
        "roe": pe,
    }
    path = os.path.join(DATA_DIR, f"{ex}{cd}_fundamentals.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    return path, obj


def main():
    ap = argparse.ArgumentParser(description="抓取 A 股行情与财务数据到 data/")
    ap.add_argument("--symbols", required=True, help="逗号分隔，如 601857,600519")
    ap.add_argument("--days", type=int, default=320)
    ap.add_argument("--skip-fund", action="store_true", help="跳过财务数据（更快）")
    args = ap.parse_args()

    os.makedirs(DATA_DIR, exist_ok=True)
    ok, fail = [], []
    for s in [x.strip() for x in args.symbols.split(",") if x.strip()]:
        try:
            p1, rows, lim = build_daily(s, args.days)
            p2, basic = build_basic(s)
            line = f"  {basic['名称']}({basic['代码']})  日线 {len(rows)} 根  涨跌停±{lim:.0f}%  -> {os.path.basename(p1)}"
            if not args.skip_fund:
                p3, fund = build_fund(s)
                v = fund.get("valuation") or {}
                line += (f"\n     财务 {fund['board_name'] or '—'}  ROE {fund['latest'].get('ROE加权%')}%  "
                         f"PE分位 {v.get('pe_pct')}%  PB分位 {v.get('pb_pct')}%  同业 {len(fund.get('peers') or [])} 家")
            ok.append(s)
            print(line)
            time.sleep(0.4)
        except S.SourceError as e:
            fail.append((s, str(e)))
            print(f"  [失败] {s}: {e}")
    print(f"\n完成：成功 {len(ok)}，失败 {len(fail)}")
    if fail:
        for s, e in fail:
            print(f"  - {s}: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
