# -*- coding: utf-8 -*-
"""守护层与混合编排的回归测试（完全离线：用假 LLM 传输，不花 token）。

跑法：python -m tests.test_guard
覆盖：数字白名单、引用校验、schema、单向收紧、红队证据门槛、无 key 降级、假客户端全链路。
"""
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, "astock_agents"))

import tempfile

import hybrid                      # noqa: E402
from llm import guard              # noqa: E402
from llm import trace as _trace    # noqa: E402

_trace.LOG_DIR = os.path.join(tempfile.mkdtemp(prefix="hermes-test-"), "llm")   # 测试不污染生产审计日志

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f"  {detail}" if detail and not cond else ""))


FACTS = {
    "meta": {"symbol": "sh600000", "name": "测试股", "bars": 321, "data_range": ["2025-01-02", "2026-12-10"]},
    "quote": {"price": 10.5, "pct": -1.2, "pe_ttm": 12.7, "pb": 1.44, "volume_ratio": 0.77},
    "AGENT1_DATA": {"TREND": "震荡", "MOMENTUM": "中", "VOLUME_SIGNAL": "缩量", "VOLATILITY": "中",
                    "RISK_LEVEL": "中",
                    "_EVIDENCE": {"收盘": 10.5, "MA20": 11.2, "RSI14": 44.9, "年化波动率%": 37.3,
                                  "60日最大回撤%": -15.7, "5日/20日均量比": 0.77}},
    "AGENT2_TECH": {"MA_STRUCTURE": "混乱", "MACD_SIGNAL": "死叉", "RSI_STATUS": "中性",
                    "SIGNAL": "卖出", "_EVIDENCE": {"DIF": 0.001, "DEA": 0.024, "MACD柱": -0.045}},
    "AGENT3_FUND": {"VALUATION": "高估", "PROFIT_QUALITY": "中", "INDUSTRY_RANK": "龙头",
                    "FINANCIAL_RISK": "低",
                    "_EVIDENCE": {"PE(TTM)": 12.7, "PE历史分位%": 75.5, "PB": 1.44, "PB历史分位%": 99.0,
                                  "ROE(加权)%": 9.4, "PE较行业中位%": -34.0}},
    "AGENT4_RISK": {"RISK_LEVEL": "中", "SPECIAL_RISK": "无", "LIQUIDITY": "好",
                    "RISK_FACTORS": ["换手率0.07%，交易清淡"], "_EVIDENCE": {"综合风险分": 3}},
    "AGENT5_PM": {"DECISION": "观望", "CONFIDENCE": 27, "KEY_FACTORS": ["技术信号卖出"],
                  "RISK_WARNING": "存在中等风险；估值偏高，请自行控制仓位。",
                  "_AUDIT": ["均线混乱 -2", "MACD死叉 -8", "规则2触发: 置信度27<60 → DECISION=观望"]},
    "CALIBRATION": {"percentiles": {"vol": 71.3, "ret20": 52.0, "vol_ratio": 16.4}, "regime": True},
    "levels": {"K线收盘": 10.5, "MA60": 12.25},
}

GOOD_ANALYST = {
    "role": "data",
    "summary": "收盘10.5低于MA20的11.2，RSI14为44.9，量比0.77属缩量。",
    "points": [
        {"claim": "收盘10.5跌破MA20的11.2，短期偏弱",
         "cites": ["AGENT1_DATA._EVIDENCE.收盘", "AGENT1_DATA._EVIDENCE.MA20"], "stance": "bear"},
    ],
    "watch": ["若收盘站上MA20则推翻"],
    "risk_flags": [],
}

GOOD_CRITIC = {
    "challenges": [
        {"target": "技术信号卖出", "reason": "RSI14为44.9仍属中性，卖出结论偏激进",
         "cites": ["AGENT2_TECH.RSI_STATUS", "AGENT1_DATA._EVIDENCE.RSI14"], "severity": "medium"},
        {"target": "估值高估", "reason": "PE较行业中位-34.0%，分位与相对估值方向不一致",
         "cites": ["AGENT3_FUND._EVIDENCE.PE较行业中位%", "AGENT3_FUND._EVIDENCE.PE历史分位%"],
         "severity": "high"},
    ],
    "verdict": "dissent",
    "risk_escalation": "high",
    "confidence_cut": 10,
    "note": "证据链有缺口。",
}


# ---------------------------------------------------------------- 静音假客户端
class FakeClient:
    def __init__(self, payloads):
        self.payloads = payloads
        self.calls = 0

    def chat(self, messages, max_tokens=None, temperature=None, json_mode=True):
        self.calls += 1
        sys_prompt = messages[0]["content"]
        role = "critic" if "红队" in sys_prompt else (
            "fund" if "基本面" in sys_prompt else ("tech" if "技术面" in sys_prompt else "data"))
        import json
        return {"text": json.dumps(self.payloads[role], ensure_ascii=False),
                "usage": {"total_tokens": 100}, "latency_ms": 1, "model": "fake", "attempts": 1}


# ---------------------------------------------------------------- 用例
def test_numbers():
    wl = guard.number_whitelist(FACTS)
    check("白名单：真实数字通过", guard.find_bad_numbers("RSI14 44.9，年化波动 37.3%，MA20 11.2", wl) == [])
    check("白名单：四舍五入容忍", guard.find_bad_numbers("分位 76%", wl) == [])
    bad = guard.find_bad_numbers("净利率 18.6%，营收增速 25%", wl)
    check("白名单：幻觉数字被抓", set(bad) == {"18.6", "25"}, str(bad))
    check("白名单：日期/指标名不误判", guard.find_bad_numbers("2026-12-10 MA20 收盘 10.5", wl) == [])


def test_citations():
    v = guard.verify_analyst(GOOD_ANALYST, FACTS)
    check("引用：合法输出通过", v["ok"] and len(v["items"]) == 1)

    bad = dict(GOOD_ANALYST)
    bad["points"] = [{"claim": "收盘10.5跌破MA20", "cites": ["AGENT2_TECH._EVIDENCE.MA_STRUCTURE"]}]
    v = guard.verify_analyst(bad, FACTS)
    check("引用：不存在的路径被丢弃", (not v["ok"]) and v["dropped"][0]["cites"])

    mixed = dict(GOOD_ANALYST)
    mixed["points"] = GOOD_ANALYST["points"] + [
        {"claim": "RSI 44.9 中性", "cites": ["AGENT2_TECH._EVIDENCE.NOT_EXIST"]}]
    v = guard.verify_analyst(mixed, FACTS)
    check("引用：部分丢弃、其余保留", v["ok"] and len(v["items"]) == 1 and len(v["dropped"]) == 1)

    hall = dict(GOOD_ANALYST)
    hall["summary"] = "毛利率 88.8%，极其赚钱"
    check("引用：summary 幻觉数字整条作废", not guard.verify_analyst(hall, FACTS)["ok"])

    schema_bad = {"role": "data"}
    check("schema：缺字段被拒", not guard.verify_analyst(schema_bad, FACTS)["ok"])


def test_critic():
    v = guard.verify_critic(GOOD_CRITIC, FACTS)
    check("红队：合法质疑通过", v["ok"] and len(v["challenges"]) == 2)

    weak = dict(GOOD_CRITIC)
    weak["challenges"] = [{"target": "x", "reason": "RSI14为44.9", "cites": ["AGENT1_DATA._EVIDENCE.RSI14"],
                           "severity": "medium"}]
    v = guard.verify_critic(weak, FACTS)
    check("红队：只有 1 条 medium 质疑 → 取消风险上调", v["escalation"] == "none", str(v["escalation"]))

    strong = dict(GOOD_CRITIC)
    strong["challenges"] = [GOOD_CRITIC["challenges"][1]]      # 1 条 high、2 个引用
    v = guard.verify_critic(strong, FACTS)
    check("红队：1 条 high + 2 引用 → 维持 high", v["escalation"] == "high", str(v["escalation"]))

    two_med = dict(GOOD_CRITIC)
    two_med["challenges"] = [GOOD_CRITIC["challenges"][0], GOOD_CRITIC["challenges"][0]]
    v = guard.verify_critic(two_med, FACTS)
    check("红队：2 条 medium → 可升到 medium", v["escalation"] == "medium", str(v["escalation"]))

    none_ev = dict(GOOD_CRITIC)
    none_ev["challenges"] = [{"target": "x", "reason": "无依据", "cites": ["BAD.PATH"]}]
    v = guard.verify_critic(none_ev, FACTS)
    check("红队：无有效证据 → 取消上调与下调",
          v["escalation"] == "none" and v["cut"] == 0, f'{v["escalation"]}/{v["cut"]}')


def test_monotonic():
    r = guard.apply_constraints("观望", 27, "中", "high", 10, ["x"])
    check("单向：风险上调到高 → 不买/0",
          r["decision"] == "不买" and r["confidence"] == 0 and r["risk_level"] == "高")

    r = guard.apply_constraints("买入", 72, "低", "none", 5)
    check("单向：置信度下调可把买入压成观望", r["decision"] == "观望" and r["confidence"] == 67)

    r = guard.apply_constraints("观望", 45, "中", "none", 0)
    check("单向：无收紧时结论不变", r["decision"] == "观望" and not r["changed"])

    r = guard.apply_constraints("不买", 0, "高", "high", 20)
    check("单向：已是高风险不会反向放宽", r["decision"] == "不买" and r["risk_level"] == "高")

    r = guard.apply_constraints("买入", 80, "低", "medium", 0)
    check("单向：medium 只升一档到中，买入保持不变",
          r["risk_level"] == "中" and r["decision"] == "买入")


def test_hybrid_offline():
    cfg = {"enabled": False, "available": False, "api_key": None}
    out = hybrid.run({"meta": {}, "QUOTE": {}}, cfg=cfg)
    check("降级：无 key 时返回未启用而不抛错",
          out["enabled"] is False and "reason" in out)

    from llm import cache as llm_cache
    cfg2 = {"enabled": True, "available": True, "api_key": "fake", "model": "fake",
            "cache": False, "concurrency": 2, "max_tokens": 500}
    payloads = {"data": GOOD_ANALYST, "tech": GOOD_ANALYST, "fund": GOOD_ANALYST, "critic": GOOD_CRITIC}
    fake = FakeClient(payloads)
    res = {"meta": FACTS["meta"], "QUOTE": FACTS["quote"],
           "AGENT1_DATA": FACTS["AGENT1_DATA"], "AGENT2_TECH": FACTS["AGENT2_TECH"],
           "AGENT3_FUND": FACTS["AGENT3_FUND"], "AGENT4_RISK": FACTS["AGENT4_RISK"],
           "AGENT5_PM": dict(FACTS["AGENT5_PM"]), "CALIBRATION": FACTS["CALIBRATION"]}
    out = hybrid.run(res, cfg=cfg2, client=fake, use_cache=False)
    check("编排：三个分析员 + 红队都跑通",
          out["enabled"] and out["guard"]["passed"] == 3 and out["critic"]["ok"], str(out.get("guard")))
    check("编排：约束算出风险上调与决策收紧",
          out["constraints"]["risk_level"] == "高" and out["constraints"]["decision"] == "不买")

    changed = hybrid.apply_to_result(res, out)
    check("编排：落盘后 PM 与 Agent4 同步收紧",
          changed and res["AGENT5_PM"]["DECISION"] == "不买"
          and res["AGENT4_RISK"]["RISK_LEVEL"] == "高"
          and any("AI收紧" in x for x in res["AGENT5_PM"]["_AUDIT"]))

    # 红队输出被串改成非法 JSON 时，整条链路应降级而不是崩
    class Broken(FakeClient):
        def chat(self, messages, max_tokens=None, temperature=None, json_mode=True):
            if "红队" in messages[0]["content"]:
                return {"text": "这不是 JSON", "usage": {}, "latency_ms": 1, "model": "fake", "attempts": 1}
            return super().chat(messages, max_tokens, temperature, json_mode)

    res2 = dict(res)
    res2["AGENT5_PM"] = dict(FACTS["AGENT5_PM"])
    out2 = hybrid.run(res2, cfg=cfg2, client=Broken(payloads), use_cache=False)
    check("编排：红队输出非法 → 降级且不改结论",
          out2["critic"]["ok"] is False and (out2["constraints"] is None))


def main():
    test_numbers()
    test_citations()
    test_critic()
    test_monotonic()
    test_hybrid_offline()
    print(f"\n通过 {len(PASS)}，失败 {len(FAIL)}")
    if FAIL:
        print("失败用例：" + "；".join(FAIL))
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
