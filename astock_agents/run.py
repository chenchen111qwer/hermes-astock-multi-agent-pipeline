# -*- coding: utf-8 -*-
"""五 Agent 流水线：本地 JSON -> 5 个 Agent 依次分析 -> 研报文本 -> 最终决策。

用法：
    python -m astock_agents.run 601857
    python -m astock_agents.run sh601857 --json          # 只输出原始 JSON
    python -m astock_agents.run 601857 --save result.json
    python -m astock_agents.run 601857 --no-state        # 不写迭代记录
"""
import argparse
import json
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import agents as A          # noqa: E402
import calibration as CAL   # noqa: E402
import chartdata as CD      # noqa: E402
import indicators as ind    # noqa: E402
import loader as L          # noqa: E402
import research as RSH      # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
STATE_DIR = os.path.join(HERE, "state")


# ------------------------------------------------------------ 迭代记录
def _load_prev(symbol):
    p = os.path.join(STATE_DIR, symbol + ".json")
    if not os.path.exists(p):
        return None
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return None


def _save_state(symbol, obj):
    os.makedirs(STATE_DIR, exist_ok=True)
    p = os.path.join(STATE_DIR, symbol + ".json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)


def _num(v):
    try:
        return round(float(v), 2)
    except (TypeError, ValueError):
        return None


def _delta(prev, cur):
    """与上一次运行比对：结论变了没有、指标动了多少"""
    if not prev:
        return {
            "first_run": True,
            "ran_at": cur["ran_at"],
            "items": [{"name": "首次运行", "from": "—",
                       "to": f"{cur['decision']} / {cur['confidence']}%",
                       "change": "已建立基线，下次运行即开始比对"}],
        }
    items = []
    if prev.get("decision") != cur["decision"]:
        items.append({"name": "决策", "from": prev.get("decision"), "to": cur["decision"], "change": "结论变更"})
    if prev.get("confidence") != cur["confidence"]:
        d = (cur["confidence"] or 0) - (prev.get("confidence") or 0)
        items.append({"name": "置信度", "from": f"{prev.get('confidence')}%", "to": f"{cur['confidence']}%",
                      "change": f"{d:+d} 个百分点"})
    if prev.get("risk_level") != cur["risk_level"]:
        items.append({"name": "风险等级", "from": prev.get("risk_level"), "to": cur["risk_level"],
                      "change": "风险档位变化"})
    for key, label, unit in [("close", "收盘价", ""), ("vol_annual", "年化波动", "%"),
                             ("ret20", "近20日涨跌", "%"), ("vol_ratio", "5/20量比", "")]:
        a = (prev.get("metrics") or {}).get(key)
        b = cur["metrics"].get(key)
        if a is None or b is None or abs(b - a) < 1e-9:
            continue
        items.append({"name": label, "from": f"{a}{unit}", "to": f"{b}{unit}", "change": f"{b - a:+.2f}{unit}"})
    if not items:
        items.append({"name": "无实质变化", "from": "—", "to": "—", "change": "数据未更新或指标与上次一致"})
    return {"first_run": False, "ran_at": cur["ran_at"], "prev_at": prev.get("ran_at"), "items": items}


def _lag(data):
    """快照日期是否晚于最后一根日线"""
    import re
    basic = (data.get("files") or {}).get("basic") or ""
    m = re.search(r"_daily_basic_(\d{8})", basic)
    if not m or not data.get("range") or not data["range"][1]:
        return False
    snap = f"{m.group(1)[:4]}-{m.group(1)[4:6]}-{m.group(1)[6:]}"
    return snap > data["range"][1]


# ------------------------------------------------------------ 主流程
def run(code, write_state=True, research=True, ai=False, ai_cfg=None, ai_client=None):
    data = L.load_all(code)
    snap = ind.snapshot(data["kline"])
    suff = ind.sufficiency(snap)
    warn = CD.qc(data["kline"], data["quote"].get("limit_pct") or 10.0)["errors"]
    qc = CD.qc(data["kline"], data["quote"].get("limit_pct") or 10.0)
    cal = CAL.build(data["kline"], snap)

    a1 = A.data_agent(snap, data["quote"], suff, cal=cal)
    a2 = A.tech_agent(snap)
    a3 = A.fund_agent(data)
    a4 = A.risk_agent(snap, data["quote"], a1, a2, a3, events=qc["events"])
    a5 = A.pm_agent(a1, a2, a3, a4, snap, data["quote"])
    user = user_view(a5, a1, a2, a3, a4, data)

    res = {
        "meta": {
            "symbol": data["symbol"],
            "name": data["quote"]["name"],
            "board": data["quote"]["board"],
            "data_range": list(data["range"]),
            "bars": snap["bars"],
            "files": data["files"],
            "sufficiency": suff,
            "data_warnings": warn,
            "data_qc": qc,
            "snapshot_lag": _lag(data),
            "adjusted": data.get("is_adjusted"),
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        },
        "QUOTE": data["quote"],
        "CALIBRATION": cal,
        "AGENT1_DATA": a1,
        "AGENT2_TECH": a2,
        "AGENT3_FUND": a3,
        "AGENT4_RISK": a4,
        "AGENT5_PM": a5,
        "USER_VIEW": user,
    }

    # ---- AI 层（可选）：只做解读与「单向收紧」，任何失败都不影响规则结论
    res["_LEVELS"] = CD._levels(snap, data["quote"])
    ai_block = None
    if ai:
        try:
            import hybrid
            ai_block = hybrid.run(res, cfg=ai_cfg, client=ai_client)
            if hybrid.apply_to_result(res, ai_block):
                res["USER_VIEW"] = user_view(res["AGENT5_PM"], a1, a2, a3, a4, data)
        except Exception as e:  # noqa: BLE001
            ai_block = {"enabled": True, "available": False,
                        "error": f"{type(e).__name__}: {e}"}
    res["AI"] = ai_block

    # ---- 研报文本
    ctx = {
        "meta": res["meta"], "quote": data["quote"], "a1": a1, "a2": a2, "a3": a3,
        "a4": a4, "pm": a5, "levels": CD._levels(snap, data["quote"]),
        "anomalies": warn, "snap": snap, "cal": cal, "fund": data.get("fundamentals"),
        "snap_state": "可用（存在数据告警）" if warn else "齐全",
        "snap_ma20": snap["ma20"], "snap_ret20": snap["ret20"],
    }
    res["RESEARCH"] = RSH.build(ctx) if research else None

    # ---- 迭代比对（基线按「数据日」存：同一天重复看页面不会把基线刷掉，
    #      始终拿今天最新数据 vs 上一个数据日的结论，才是可读的迭代）
    cur = {
        "run_date": data["range"][1],
        "ran_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "decision": a5["DECISION"], "confidence": a5["CONFIDENCE"],
        "risk_level": a4["RISK_LEVEL"],
        "metrics": {
            "close": _num(snap["close"]), "vol_annual": _num(snap["vol_annual"]),
            "ret20": _num(snap["ret20"]),
            "vol_ratio": _num((snap["vol_feat"] or {}).get("ratio_5_20")),
        },
    }
    prev = _load_prev(data["symbol"])
    res["ITERATION"] = _delta(prev, cur)
    if write_state and (prev is None or prev.get("run_date") != cur["run_date"]
                        or prev.get("decision") != cur["decision"]):
        _save_state(data["symbol"], cur)
    return res


# ------------------------------------------------------------ 用户版（通俗，≤28字）
def user_view(pm, a1, a2, a3, a4, data):
    q = data["quote"]
    reasons = []

    if pm["DECISION"] == "不买":
        # 短路否决时，理由必须以风险为主，不能和结论唱反调
        if a1["VOLATILITY"] == "高":
            reasons.append("最近上蹿下跳，波动太大")
        if (a1["_EVIDENCE"].get("60日最大回撤%") or 0) <= -15:
            reasons.append("前一阵跌得比较狠，元气没恢复")
        if a1["TREND"] == "下跌":
            reasons.append("股价跌破均线，走势向下")
        if a4["LIQUIDITY"] == "差":
            reasons.append("成交太少，想卖可能卖不掉")
        if len(reasons) < 2:
            reasons.append("风险偏高，不适合现在买")
        reasons.append("风险太大，不值得为这点机会冒险")
    else:
        reasons.append({
            "上涨": "股价在均线之上，走势向上",
            "下跌": "股价跌破均线，走势向下",
            "震荡": "股价上下拉锯，方向不明",
        }[a1["TREND"]])

        reasons.append({
            "放量": "最近成交明显放大",
            "缩量": "成交在萎缩，买盘不积极",
            "正常": "成交量正常，没有异动",
        }[a1["VOLUME_SIGNAL"]])

        if a2["MACD_SIGNAL"] == "金叉":
            reasons.append("短期指标刚转好")
        elif a2["MACD_SIGNAL"] == "死叉":
            reasons.append("短期指标已走坏")
        elif a2["RSI_STATUS"] == "超买":
            reasons.append("涨得有点急，容易回调")
        elif a2["RSI_STATUS"] == "超卖":
            reasons.append("跌得有点多，可能反弹")
        else:
            reasons.append({
                "多头": "短期均线压着长期均线，趋势健康",
                "空头": "短期均线在长期均线下面，趋势偏弱",
                "混乱": "均线纠缠在一起，还没选方向",
            }[a2["MA_STRUCTURE"]])

        pe = q.get("pe_ttm")
        if a3["VALUATION"] == "低估":
            reasons.append(f"市盈率{pe:.0f}倍，价格相对便宜" if pe else "估值不高，价格相对便宜")
        elif a3["VALUATION"] == "高估":
            reasons.append(f"市盈率{pe:.0f}倍，买得有点贵" if pe else "估值偏高，买得有点贵")
        else:
            reasons.append(f"市盈率{pe:.0f}倍，估值不高不低" if pe else "估值处于正常水平")

        if a3["PROFIT_QUALITY"] == A.UNKNOWN:
            reasons.append("没有财报数据，只看价格和估值")

        if a4["RISK_LEVEL"] == "高":
            reasons.append("风险偏高，不建议碰")
        elif a4["RISK_LEVEL"] == "中":
            reasons.append("有一定风险，注意控制仓位")
        else:
            reasons.append("波动不大，风险可控")

    reasons = [r for r in reasons if len(r) <= 28][:4]

    head = {
        "买入": "可以考虑买入",
        "观望": "先看着，别急着动手",
        "不买": "这票现在不建议买",
    }[pm["DECISION"]]

    return {
        "名称": f"{data['quote']['name']}（{data['symbol']}）",
        "DECISION": pm["DECISION"],
        "CONFIDENCE": f"{pm['CONFIDENCE']}%",
        "一句话": head,
        "REASONS": reasons,
        "RISK": pm["RISK_WARNING"],
    }


# ------------------------------------------------------------ 打印
def _dump(title, obj):
    print(f"\n{'=' * 66}\n{title}\n{'=' * 66}")
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def _print_ai(ai):
    """CLI 里的 AI 复核摘要：通过/被拒都说清楚，不留黑箱。"""
    if not ai:
        print("  未启用（加 --ai 开启）")
        return
    if not ai.get("enabled") or not ai.get("available"):
        print(f"  未运行：{ai.get('reason') or ai.get('error') or '未知原因'}")
        return
    c = ai.get("config") or {}
    print(f"  模型 {c.get('model')}  key 来源 {c.get('key_source')}  "
          f"缓存命中 {ai.get('cache_hits')}  tokens {ai.get('tokens')}  "
          f"通过 {(ai.get('guard') or {}).get('passed')}/3")
    for a in ai.get("analysts") or []:
        print(f"  [{'✓' if a.get('ok') else '✗'}] {a['role']}：{a.get('summary') or a.get('error') or '—'}")
        for p in (a.get("points") or [])[:3]:
            print(f"        · {p['claim']}   ← {', '.join(p['cites'])}")
        for d in (a.get("dropped") or [])[:2]:
            print(f"        ✗ 丢弃 {d['where']}：无效引用 {d['cites']} 幻觉数字 {d['numbers']}")
        for w in (a.get("watch") or [])[:2]:
            print(f"        ◇ 反证：{w}")
    cr = ai.get("critic") or {}
    if cr.get("ok"):
        print(f"  红队 verdict={cr.get('verdict')}  风险上调={cr.get('escalation')}  "
              f"置信度下调={cr.get('cut')}  质疑 {len(cr.get('challenges') or [])} 条")
        for ch in (cr.get("challenges") or [])[:3]:
            print(f"        · [{ch.get('severity')}] {ch.get('reason')}   ← {', '.join(ch['cites'])}")
    else:
        print(f"  红队未完成：{cr.get('error')}")
    for line in (ai.get("constraints") or {}).get("audit") or []:
        print(f"  {line}")



def main():
    ap = argparse.ArgumentParser(description="A股五Agent决策流水线（本地数据）")
    ap.add_argument("code", help="股票代码，如 601857 / sh601857")
    ap.add_argument("--json", action="store_true", help="只输出完整 JSON")
    ap.add_argument("--save", help="把完整结果写入指定文件")
    ap.add_argument("--no-state", action="store_true", help="不写迭代记录")
    ap.add_argument("--ai", action="store_true",
                    help="调用 LLM 做解读与红队质疑（需 API key；失败自动降级为规则版）")
    args = ap.parse_args()

    try:
        res = run(args.code, write_state=not args.no_state, ai=args.ai)
    except L.DataMissing as e:
        print(f"[数据缺失] {e}", file=sys.stderr)
        sys.exit(2)

    if args.save:
        with open(args.save, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=2)
        print(f"已保存 -> {args.save}")

    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return

    m = res["meta"]
    print(f"\n标的：{m['name']}（{m['symbol']}）  {m['board']}")
    print(f"数据：{m['files']['daily']} + {m['files']['basic']}")
    print(f"区间：{m['data_range'][0]} ~ {m['data_range'][1]}（{m['bars']} 根日线）")
    print(f"口径：{m['sufficiency']}")

    _dump("Agent 1  DATA_AGENT（量化数据分析师）", res["AGENT1_DATA"])
    _dump("Agent 2  TECH_AGENT（技术分析专家）", res["AGENT2_TECH"])
    _dump("Agent 3  FUND_AGENT（基本面分析师）", res["AGENT3_FUND"])
    _dump("Agent 4  RISK_AGENT（风险控制官）", res["AGENT4_RISK"])

    pm = dict(res["AGENT5_PM"])
    audit = pm.pop("_AUDIT")
    _dump("Agent 5  PM_AGENT（核心决策·内部分析）", pm)

    print(f"\n{'-' * 66}\n决策审计链（分数如何算出来的）\n{'-' * 66}")
    for i, line in enumerate(audit, 1):
        print(f"  {i:2d}. {line}")

    print(f"\n{'-' * 66}\n研报文本（{res['RESEARCH']['section_count']} 节 / "
          f"约 {res['RESEARCH']['char_count']} 字）\n{'-' * 66}")
    for s in res["RESEARCH"]["sections"]:
        print(f"\n【{s['title']}】  ({s['skill']})")
        for p in s["paras"]:
            print(f"  {p}")
        for b in s["bullets"]:
            print(f"  · {b}")
        if s["table"]:
            print("  " + " | ".join(str(h) for h in s["table"]["headers"]))
            for row in s["table"]["rows"]:
                print("  " + " | ".join(str(c) for c in row))

    print(f"\n{'-' * 66}\nAI 复核（LLM 只能收紧，不能放宽）\n{'-' * 66}")
    _print_ai(res.get("AI"))

    print(f"\n{'-' * 66}\n与上次运行比对\n{'-' * 66}")
    for it in res["ITERATION"]["items"]:
        print(f"  {it['name']}: {it['from']} → {it['to']}  ({it['change']})")

    _dump("对用户展示版本", res["USER_VIEW"])
    print("\n注：本结论由确定性规则系统生成，仅供研究，不构成投资建议。")


if __name__ == "__main__":
    main()
