# -*- coding: utf-8 -*-
"""PM_AGENT 硬规则与分支的回归测试（不联网、不依赖行情数据）。

跑法：python -m tests.test_pm
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "astock_agents"))

import agents as A  # noqa: E402


def mk(trend="上涨", mom="强", vol="放量", volat="低", drisk="低",
       ma="多头", rsi="中性", macd="金叉", sig="买入",
       val="低估", pq="优", ir="龙头", fr="低",
       risk="低", lq="好", special="无", factors=None):
    data_a = {"TREND": trend, "MOMENTUM": mom, "VOLUME_SIGNAL": vol,
              "VOLATILITY": volat, "RISK_LEVEL": drisk, "_EVIDENCE": {}}
    tech_a = {"TREND": "多头" if ma == "多头" else "震荡", "MA_STRUCTURE": ma,
              "RSI_STATUS": rsi, "MACD_SIGNAL": macd, "SIGNAL": sig, "_EVIDENCE": {}}
    fund_a = {"VALUATION": val, "PROFIT_QUALITY": pq, "INDUSTRY_RANK": ir,
              "FINANCIAL_RISK": fr, "_EVIDENCE": {}}
    risk_a = {"RISK_LEVEL": risk, "RISK_FACTORS": factors or ["测试风险"],
              "LIQUIDITY": lq, "SPECIAL_RISK": special, "_EVIDENCE": {}}
    return data_a, tech_a, fund_a, risk_a


def check(name, expect_decision, expect_conf=None, **kw):
    a = mk(**kw)
    out = A.pm_agent(a[0], a[1], a[2], a[3], {}, {})
    ok = out["DECISION"] == expect_decision
    if expect_conf is not None:
        ok = ok and ((out["CONFIDENCE"] >= expect_conf[0]) and (out["CONFIDENCE"] <= expect_conf[1]))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: DECISION={out['DECISION']} CONF={out['CONFIDENCE']}"
          f"  期望={expect_decision}{'' if expect_conf is None else f' conf in {expect_conf}'}")
    if not ok:
        print("      审计:", out["_AUDIT"])
    return ok


def main():
    ok = True
    # 规则1：任一风险为高 → 不买（短路，置信度0）
    ok &= check("规则1-Agent4高风险短路", "不买", (0, 0), risk="高")
    ok &= check("规则1-Agent1高风险短路", "不买", (0, 0), drisk="高")
    # 趋势最好的一档 → 买入
    ok &= check("全面强势 → 买入", "买入", (70, 99))
    # 规则2：置信度不足 → 观望
    ok &= check("全面弱势 → 观望", "观望", None, trend="下跌", mom="弱", ma="空头",
                rsi="中性", macd="死叉", sig="卖出", val="高估", pq="差", ir="末尾",
                fr="高", risk="中", volat="高", vol="正常", lq="中")
    # 规则3：技术看多但基本面差 → 观望
    ok &= check("技术多+基本面差 → 观望(冲突)", "观望", None, val="高估", pq="差", fr="高", ir="末尾")
    # 技术看空但估值便宜 → 观望(冲突)
    ok &= check("技术空+估值低 → 观望(冲突)", "观望", None, ma="空头", sig="卖出",
                macd="死叉", trend="下跌", mom="弱")
    # 特殊风险事件（ST/停牌）→ 直接不买，不是"观望"
    ok &= check("ST/停牌类特殊风险", "不买", (0, 0), special="有")
    print("\n全部通过" if ok else "\n存在失败用例")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
