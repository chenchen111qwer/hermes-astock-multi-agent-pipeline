# -*- coding: utf-8 -*-
"""角色 Prompt（版本化）。

改 prompt 必须同时改 PROMPT_VERSION —— 缓存 key 里带版本号，
否则旧缓存会继续命中，测出来的效果和实际不符。
"""
import json

PROMPT_VERSION = "p2"

SYSTEM = (
    "你是 A 股投研团队的{role}。你只做「解读与质疑」，不做买卖判断——"
    "买卖结论由确定性规则引擎给出，你无权修改。\n"
    "硬性要求：\n"
    "1. 只能使用 facts 里出现的数值。禁止自行计算、禁止估算、禁止引入外部常识数字（如行业平均值）。\n"
    "2. 每条结论必须给 cites：facts 里的字段路径（点号分隔），例如 "
    "AGENT1_DATA._EVIDENCE.RSI14。路径不存在视为无效，整条会被丢弃。\n"
    "3. 数据缺失（值为「未知」或 null）时直接说缺什么，不许推断补齐。\n"
    "4. 只输出 JSON 对象，不要 markdown、不要代码块、不要解释性前后缀。\n"
)

ROLE_NAMES = {
    "data": "数据面分析师（趋势/动量/量能/波动）",
    "tech": "技术面分析师（均线结构/RSI/MACD/信号）",
    "fund": "基本面分析师（估值/盈利质量/行业地位/财务风险）",
    "critic": "风控红队（专门找上面三位的漏洞）",
}

# 字段语义说明：没有这段，模型会拿"当日快照"去否定"一年分位"，把口径差异当成矛盾
FIELD_SEMANTICS = (
    "字段语义（避免误判为矛盾）：\n"
    "- AGENT4_RISK.SPECIAL_RISK 只表示 ST/停牌/退市类事件；涨停/跌停属于正常行情事件，"
    "写在 AGENT4_RISK.RISK_FACTORS 里并已计入风险分。\n"
    "- CALIBRATION.* 是按该股自身一年分布算的分位；quote.* 是当日快照，两者口径不同，"
    "不能用当日值去否定分位结论。\n"
    "- AGENT1_DATA._EVIDENCE 里的「口径·xx」写明该档位用的是分位还是固定阈值。\n"
    "- 缺失值写作「未知」或 null 时，正确做法是标注缺失，不要推断补齐。\n"
    "- 上调风险只能基于可量化、且确实是「恶化」的证据；行业结构性特征"
    "（如银行/保险天然高负债率、周期股天然高毛利波动）不构成上调理由，"
    "除非同时出现现金流或净利恶化的引用。\n"
)

ANALYST_SCHEMA_HINT = {
    "role": "data | tech | fund",
    "summary": "一句话总结（<=60 字，必须含至少一个 facts 里的数值）",
    "points": [{"claim": "结论（含数值）", "cites": ["字段路径"], "stance": "bull | bear | neutral"}],
    "watch": ["反证条件：出现什么数据就该推翻这条判断"],
    "risk_flags": [{"flag": "风险点（含数值）", "cites": ["字段路径"], "severity": "high | medium | low"}],
}

CRITIC_SCHEMA_HINT = {
    "challenges": [{"target": "被质疑的结论", "reason": "为什么站不住（含数值）",
                    "cites": ["字段路径"], "severity": "high | medium | low"}],
    "verdict": "agree | dissent",
    "risk_escalation": "none | medium | high",
    "confidence_cut": "0-20 的整数，只能下调不能上调",
    "note": "一句话总评（含数值）",
}


def sample_paths(facts, limit=14):
    """从 facts 里抽一批真实的点号路径，喂给模型当格式参考（避免它瞎编字段名）。"""
    out = []

    def walk(node, prefix):
        if len(out) >= limit:
            return
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, f"{prefix}.{k}" if prefix else str(k))
        elif isinstance(node, list):
            if node and isinstance(node[0], (dict, list)):
                walk(node[0], f"{prefix}.0")
        elif isinstance(node, (int, float)) and not isinstance(node, bool):
            out.append(prefix)

    for k, v in facts.items():
        walk(v, str(k))
    return out


def analyst_messages(role, facts):
    who = ROLE_NAMES.get(role) or role
    sys = SYSTEM.format(role=who)
    user = (
        f"以下是 {facts.get('meta', {}).get('name', '')}"
        f"（{facts.get('meta', {}).get('symbol', '')}）的全部可用事实：\n"
        + json.dumps(facts, ensure_ascii=False, separators=(",", ":"))
        + "\n\n【可直接引用的字段示例（格式参考，facts 里其他真实路径同样可以）】\n"
        + ", ".join(sample_paths(facts))
        + "\n\n" + FIELD_SEMANTICS
        + "\n只从你负责的角度（" + who + "）解读，"
        "输出符合下面结构的 JSON：\n"
        + json.dumps(ANALYST_SCHEMA_HINT, ensure_ascii=False)
        + "\n篇幅限制：points 最多 3 条、每条 claim ≤60 字；watch 最多 2 条；"
          "risk_flags 最多 2 条。总输出控制在 900 tokens 内，务必是完整合法的 JSON。"
    )
    return [{"role": "system", "content": sys}, {"role": "user", "content": user}]


def critic_messages(facts, analyst_outputs):
    sys = SYSTEM.format(role=ROLE_NAMES["critic"])
    user = (
        "规则引擎已经给出结论，下面是它用到的事实和三位分析师的解读。"
        "你的任务是挑刺：哪条结论证据不足、哪处逻辑跳跃、哪个风险被低估。\n\n"
        "【facts】\n" + json.dumps(facts, ensure_ascii=False, separators=(",", ":")) +
        "\n\n【分析师输出】\n" + json.dumps(analyst_outputs, ensure_ascii=False, separators=(",", ":")) +
        "\n\n【可直接引用的字段示例】\n" + ", ".join(sample_paths(facts)) +
        "\n\n" + FIELD_SEMANTICS +
        "\n\n只输出 JSON：\n" + json.dumps(CRITIC_SCHEMA_HINT, ensure_ascii=False) +
        "\n规则：risk_escalation=high 需要至少 2 条有效 cites，medium 需要 1 条；"
        "confidence_cut 只能压不能抬；挑不出问题就 verdict=agree、escalation=none、cut=0；"
        "challenges 最多 3 条、每条 reason ≤60 字，总输出 ≤700 tokens，必须是完整合法 JSON。"
    )
    return [{"role": "system", "content": sys}, {"role": "user", "content": user}]
