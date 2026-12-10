# -*- coding: utf-8 -*-
"""LLM 输出的守护层——整个混合架构最关键的一层。

四条铁律：

1. **引用必须真实**：每条结论/风险标记都要给 facts 里的字段路径，路径不存在即丢弃该条。
2. **数字必须白名单**：输出里出现的任何数字，必须能在 facts 里找到（允许四舍五入到 0/1/2/3 位），
   否则判为幻觉数字，整条输出作废。日期（2026-12-10）与代码（MA20）先剥离再扫。
3. **只能收紧**：风险只能上调一档、置信度只能下调、决策只能在更保守方向移动。
4. **失败即降级**：任何一项不通过，返回 ok=False 与原因，由编排层丢回模板版，绝不"带病上屏"。
"""
import re

from . import schema

MISSING = object()

# 这些词里的数字不是"数据"（代码/指标名/日期/模型名）
_STRIP_PATTERNS = [
    re.compile(r"\d{4}-\d{2}-\d{2}"),          # 2026-12-10
    re.compile(r"\d{8}"),                       # 20261210
    re.compile(r"\b(?:MA|EMA|RSI|MACD|ATR|PB|PE|DIF|DEA|BOLL|KDJ)\d*\b", re.I),
    re.compile(r"\b[A-Za-z_]{2,}\d+\b"),        # deepseek-chat-0324 之类
    re.compile(r"\d+\s*/\s*\d+\s*/\s*\d+"),     # MACD(12,26,9) 的 12/26/9
]
_NUM = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?")


def _walk_numbers(obj, out):
    if isinstance(obj, bool):
        return out
    if isinstance(obj, (int, float)):
        out.add(float(obj))
    elif isinstance(obj, str):
        for m in _NUM.finditer(obj):
            try:
                out.add(float(m.group()))
            except ValueError:
                pass
    elif isinstance(obj, dict):
        for v in obj.values():
            _walk_numbers(v, out)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _walk_numbers(v, out)
    return out


def number_whitelist(facts):
    """facts 里所有数字，以及它们四舍五入到 0/1/2/3 位后的形式（正负号都收）。"""
    raw = _walk_numbers(facts, set())
    allowed = set()
    for v in raw:
        for x in (v, abs(v)):
            allowed.add(x)
            for d in range(4):
                allowed.add(round(x, d))
    return allowed


def find_bad_numbers(text, allowed):
    """返回 text 里不在白名单上的数字（已剥离日期/指标名）。"""
    t = text or ""
    for pat in _STRIP_PATTERNS:
        t = pat.sub(" ", t)
    bad = []
    for m in _NUM.finditer(t):
        try:
            v = float(m.group())
        except ValueError:
            continue
        if not any(abs(v - a) <= 1e-9 for a in allowed):
            bad.append(m.group())
    return bad


def get_path(facts, path):
    """按 a.b.c 取 facts 里的值；不存在返回 MISSING。"""
    cur = facts
    for seg in str(path or "").split("."):
        if not seg:
            continue
        if isinstance(cur, dict) and seg in cur:
            cur = cur[seg]
        elif isinstance(cur, list) and seg.isdigit() and int(seg) < len(cur):
            cur = cur[int(seg)]
        else:
            return MISSING
    return cur


def _collect_texts(obj):
    """把输出里所有自然语言字段拼起来做数字扫描（cites 里的路径不算）。"""
    buf = []
    if isinstance(obj, str):
        buf.append(obj)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if k == "cites":
                continue
            buf += _collect_texts(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            buf += _collect_texts(v)
    return buf


def verify_analyst(out, facts, whitelist=None):
    """校验一个分析员输出。返回 dict(ok, errors, items(通过校验的条目), dropped)。"""
    allowed = whitelist or number_whitelist(facts)
    errors = schema.validate(out, schema.ANALYST_SPEC)
    if errors:
        return {"ok": False, "errors": errors, "items": [], "dropped": []}

    dropped, kept_points, kept_flags = [], [], []
    for i, p in enumerate(out.get("points") or []):
        bad_cites = [c for c in p.get("cites") or [] if get_path(facts, c) is MISSING]
        bad_nums = find_bad_numbers(p.get("claim") or "", allowed)
        if bad_cites or bad_nums:
            dropped.append({"where": f"points[{i}]", "cites": bad_cites, "numbers": bad_nums})
            continue
        kept_points.append(p)
    for i, f in enumerate(out.get("risk_flags") or []):
        bad_cites = [c for c in f.get("cites") or [] if get_path(facts, c) is MISSING]
        bad_nums = find_bad_numbers(f.get("flag") or "", allowed)
        if bad_cites or bad_nums:
            dropped.append({"where": f"risk_flags[{i}]", "cites": bad_cites, "numbers": bad_nums})
            continue
        kept_flags.append(f)

    bad_summary = find_bad_numbers(out.get("summary") or "", allowed)
    ok = bool(kept_points) and not bad_summary
    if bad_summary:
        errors.append(f"summary 含幻觉数字：{bad_summary}")
    if not kept_points:
        errors.append("没有任何条目通过引用/数字校验")
    return {"ok": ok, "errors": errors, "items": kept_points,
            "flags": kept_flags, "dropped": dropped}


def verify_critic(out, facts, whitelist=None):
    allowed = whitelist or number_whitelist(facts)
    errors = schema.validate(out, schema.CRITIC_SPEC)
    if errors:
        return {"ok": False, "errors": errors, "challenges": [],
                "escalation": "none", "cut": 0}

    kept, dropped = [], []
    for i, c in enumerate(out.get("challenges") or []):
        bad_cites = [x for x in c.get("cites") or [] if get_path(facts, x) is MISSING]
        bad_nums = find_bad_numbers(c.get("reason") or "", allowed)
        if bad_cites or bad_nums:
            dropped.append({"where": f"challenges[{i}]", "cites": bad_cites, "numbers": bad_nums})
            continue
        kept.append(c)

    esc = out.get("risk_escalation") or "none"
    cut = int(out.get("confidence_cut") or 0)
    notes = []
    total_cites = sum(len(c["cites"]) for c in kept)
    sev = [c.get("severity") or "low" for c in kept]
    high_n, med_n = sev.count("high"), sev.count("medium")

    # 风险上调必须"证据够硬"：high 档要有一条 high 级质疑且引用≥2；medium 要有一条 high 或两条 medium
    if esc == "high" and not (high_n >= 1 and total_cites >= 2):
        notes.append("风险上调到 high 但缺少 high 级质疑/引用不足，降为 medium")
        esc = "medium"
    if esc == "medium" and not (high_n >= 1 or med_n >= 2):
        notes.append("风险上调缺少 high 级质疑（或两条 medium），取消上调")
        esc = "none"
    if cut > 0 and not kept:
        notes.append("置信度下调缺有效质疑，取消")
        cut = 0
    if bad_nums := find_bad_numbers(out.get("note") or "", allowed):
        notes.append(f"note 含幻觉数字 {bad_nums}，已忽略该段文案")

    return {"ok": True, "errors": notes, "challenges": kept, "dropped": dropped,
            "escalation": esc, "cut": max(0, min(20, cut)),
            "verdict": out.get("verdict") or "agree"}


_RANK = {"低": 0, "中": 1, "高": 2}
_LEVEL = {0: "低", 1: "中", 2: "高"}
_ESC_TO_LEVEL = {"none": None, "medium": "中", "high": "高"}


def apply_constraints(decision, confidence, risk_level, escalation, cut, cites=None):
    """把 LLM 的"收紧"作用到规则结论上。只能更保守，绝不更激进。"""
    audit, changed = [], False
    new_risk = risk_level
    esc_level = _ESC_TO_LEVEL.get(escalation)
    esc_rank = _RANK[esc_level] if esc_level else None
    cur_rank = _RANK.get(risk_level, 1)

    if esc_rank is not None and esc_rank > cur_rank:
        new_risk = _LEVEL[min(cur_rank + 1, 2)]      # 一次最多上调一档
        changed = True
        audit.append(f"AI收紧·风险 {risk_level}→{new_risk}"
                     f"（引用 {', '.join(cites or []) or '—'}）")

    if new_risk == "高":
        # 风险到高这一档，规则 1 的效果必须立刻生效：决策不买、置信度归零
        if decision != "不买":
            changed = True
            audit.append(f"AI收紧·决策 {decision}→不买（风险已为高，禁止买入）")
        if confidence != 0:
            audit.append(f"AI收紧·置信度 {confidence}%→0%（风险为高，置信度无意义）")
        changed = True
        new_decision, new_conf = "不买", 0
    else:
        new_conf = max(0, int(confidence) - int(cut or 0))
        if new_conf != confidence:
            changed = True
            audit.append(f"AI收紧·置信度 {confidence}%→{new_conf}%（下调 {cut} 个百分点）")
        new_decision = decision
        if new_conf < 60:
            new_decision = "观望"
        elif new_decision == "买入" and new_conf < 70:
            new_decision = "观望"
        if new_decision != decision:
            changed = True
            audit.append(f"AI收紧·决策 {decision}→{new_decision}（只能往更保守方向，永不反向）")

    if not changed:
        audit.append("AI复核：未发现需要收紧的项，维持规则结论")

    return {"decision": new_decision, "confidence": new_conf,
            "risk_level": new_risk, "changed": changed, "audit": audit}
