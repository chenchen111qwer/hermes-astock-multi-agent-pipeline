# -*- coding: utf-8 -*-
"""选股筛选（横向对比）：把 skills.py 里的 a-share-screen 真正跑起来。

原则（同 skills.py）：
  * 筛选只产生**候选**，不产生结论；候选仍须过五 Agent 才能给决策。
  * 不按单一指标排名代替分析，每只票标出命中的规则链。
  * 输出必须带「这条规则可能怎么失效」——不写免责套话，写具体失效条件。
"""
import glob
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import loader as L          # noqa: E402
import run as R             # noqa: E402

PRESETS = {
    "all": {"name": "全部", "desc": "不做筛选，按决策置信度排序"},
    "value": {"name": "价值", "desc": "PE 处自身 30% 分位以下，且 PB < 1.5"},
    "growth": {"name": "成长", "desc": "营收同比或净利同比 ≥ 15%"},
    "quality": {"name": "质量", "desc": "ROE ≥ 15% 且 经营现金流/净利润 ≥ 0.8"},
    "leader": {"name": "龙头", "desc": "同行业市值排名前 20%"},
}

CAVEAT = {
    "value": "低 PE 分位可能是「便宜」，也可能是市场已预期盈利下滑——必须看净利同比是否还在恶化。",
    "growth": "高增速要分清是内生还是并表/低基数；单季增速的持续性比数值本身重要。",
    "quality": "ROE 高可能来自高杠杆（看资产负债率）；现金流好也可能是一次性回款。",
    "leader": "龙头地位不等于好价格，龙头在高估值时同样会杀估值。",
    "all": "未做筛选时，列表只是按置信度排序，不代表买入建议。",
}


def list_symbols():
    syms = {}
    for p in glob.glob(os.path.join(L.DATA_DIR, "*_daily_adj_*.json")):
        s = os.path.basename(p).split("_daily_adj_")[0]
        try:
            with open(p, "r", encoding="utf-8") as f:
                n = len(__import__("json").load(f))
        except Exception:  # noqa: BLE001
            continue
        if s not in syms or n > syms[s]:
            syms[s] = n
    return sorted(syms)


def _row(res):
    m, a1, a2, a3, a4, pm = (res["meta"], res["AGENT1_DATA"], res["AGENT2_TECH"],
                             res["AGENT3_FUND"], res["AGENT4_RISK"], res["AGENT5_PM"])
    q = res["QUOTE"]
    ev = a3.get("_EVIDENCE") or {}
    fund = res.get("FUNDAMENTALS") or {}
    latest = (fund.get("latest") or {}) if fund else {}
    val = (fund.get("valuation") or {}) if fund else {}
    return {
        "symbol": m["symbol"], "name": (q.get("name") or "").replace(" ", ""),
        "board": m["board"], "industry": ev.get("行业") or (fund.get("board_name") if fund else None),
        "close": q.get("price"), "pct": q.get("pct"),
        "pe": q.get("pe_ttm"), "pb": q.get("pb"),
        "pe_pct": ev.get("PE历史分位%"), "pb_pct": ev.get("PB历史分位%"),
        "roe": latest.get("ROE加权%"), "rev_yoy": latest.get("营收同比%"), "np_yoy": latest.get("净利同比%"),
        "ocf_np": latest.get("经营现金流/净利润"), "debt": latest.get("资产负债率%"),
        "cap": q.get("total_cap"),
        "decision": pm["DECISION"], "confidence": pm["CONFIDENCE"],
        "risk": a4["RISK_LEVEL"], "liquidity": a4["LIQUIDITY"],
        "trend": a1["TREND"], "momentum": a1["MOMENTUM"], "volatility": a1["VOLATILITY"],
        "ma": a2["MA_STRUCTURE"], "rsi": a2["RSI_STATUS"], "macd": a2["MACD_SIGNAL"],
        "valuation": a3["VALUATION"], "quality": a3["PROFIT_QUALITY"], "rank": a3["INDUSTRY_RANK"],
        "fin_risk": a3["FINANCIAL_RISK"],
        "has_fund": bool(fund),
        "qc_errors": len((m.get("data_qc") or {}).get("errors") or []),
        "qc_events": len((m.get("data_qc") or {}).get("events") or []),
    }


def _tags(row):
    t = []
    if row["pe_pct"] is not None and row["pe_pct"] <= 30 and (row["pb"] or 9) < 1.5:
        t.append("value")
    if (row["rev_yoy"] or -99) >= 15 or (row["np_yoy"] or -99) >= 15:
        t.append("growth")
    if (row["roe"] or 0) >= 15 and (row["ocf_np"] or 0) >= 0.8:
        t.append("quality")
    if row["rank"] == "龙头":
        t.append("leader")
    return t


def screen(preset="all"):
    rows, errors = [], []
    for sym in list_symbols():
        try:
            res = R.run(sym, write_state=False, research=False)
            res["FUNDAMENTALS"] = L.load_fundamentals(sym)
            r = _row(res)
            r["tags"] = _tags(r)
            rows.append(r)
        except Exception as e:  # noqa: BLE001
            errors.append({"symbol": sym, "error": f"{type(e).__name__}: {e}"})

    if preset in PRESETS and preset != "all":
        rows = [r for r in rows if preset in r["tags"]]

    rows.sort(key=lambda r: (-(r["confidence"] or 0), r["risk"] != "低"))
    return {
        "preset": preset,
        "presets": [{"key": k, "name": v["name"], "desc": v["desc"]} for k, v in PRESETS.items()],
        "caveat": CAVEAT.get(preset, CAVEAT["all"]),
        "total": len(rows),
        "rows": rows,
        "errors": errors,
    }


if __name__ == "__main__":
    import json
    p = sys.argv[1] if len(sys.argv) > 1 else "all"
    out = screen(p)
    print(f"筛选「{PRESETS.get(p, PRESETS['all'])['name']}」命中 {out['total']} 只")
    print(f"{'代码':10s}{'名称':10s}{'行业':12s}{'决策':6s}{'置信':>5s}{'风险':4s}{'PE':>7s}{'PE分位':>7s}{'ROE':>7s}  标签")
    for r in out["rows"]:
        print(f"{r['symbol']:10s}{r['name']:10s}{str(r['industry'])[:10]:12s}{r['decision']:6s}"
              f"{str(r['confidence']):>5s}{r['risk']:4s}"
              f"{(f'{r['pe']:.1f}' if r['pe'] else '—'):>7s}"
              f"{(f'{r['pe_pct']:.0f}%' if r['pe_pct'] is not None else '—'):>7s}"
              f"{(f'{r['roe']:.1f}%' if r['roe'] else '—'):>7s}  {','.join(r['tags']) or '—'}")
    print(f"\n规则失效条件：{out['caveat']}")
    if out["errors"]:
        print("失败：", out["errors"])
