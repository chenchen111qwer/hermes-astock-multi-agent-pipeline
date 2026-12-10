# -*- coding: utf-8 -*-
"""极简 JSON 结构校验器（不引入 jsonschema）。

只支持项目真正用到的子集：object/array/string/number/integer/boolean、
required、properties、items、enum、min/max、minItems。够用且可读。
"""

_TYPES = {
    "object": dict, "array": list, "string": str,
    "number": (int, float), "integer": int, "boolean": bool,
}


def validate(obj, spec, path="$"):
    """返回错误字符串列表（空列表 = 通过）。"""
    errs = []
    t = spec.get("type")
    if t:
        py = _TYPES[t]
        if t == "integer" and isinstance(obj, bool):
            errs.append(f"{path}: 期望 integer，实际 bool")
            return errs
        if not isinstance(obj, py):
            errs.append(f"{path}: 期望 {t}，实际 {type(obj).__name__}")
            return errs
    if "enum" in spec and obj not in spec["enum"]:
        errs.append(f"{path}: 取值 {obj!r} 不在 {spec['enum']} 内")
    if isinstance(obj, (int, float)) and not isinstance(obj, bool):
        if "minimum" in spec and obj < spec["minimum"]:
            errs.append(f"{path}: {obj} < 最小值 {spec['minimum']}")
        if "maximum" in spec and obj > spec["maximum"]:
            errs.append(f"{path}: {obj} > 最大值 {spec['maximum']}")
    if isinstance(obj, dict):
        for key in spec.get("required", []):
            if key not in obj:
                errs.append(f"{path}: 缺少必填字段 {key}")
        for key, sub in (spec.get("properties") or {}).items():
            if key in obj:
                errs += validate(obj[key], sub, f"{path}.{key}")
    if isinstance(obj, list):
        if "minItems" in spec and len(obj) < spec["minItems"]:
            errs.append(f"{path}: 至少需要 {spec['minItems']} 项，实际 {len(obj)}")
        item_spec = spec.get("items")
        if item_spec:
            for i, item in enumerate(obj):
                errs += validate(item, item_spec, f"{path}[{i}]")
    return errs


ANALYST_SPEC = {
    "type": "object",
    "required": ["role", "summary", "points"],
    "properties": {
        "role": {"type": "string"},
        "summary": {"type": "string"},
        "points": {
            "type": "array", "minItems": 1,
            "items": {
                "type": "object", "required": ["claim", "cites"],
                "properties": {
                    "claim": {"type": "string"},
                    "cites": {"type": "array", "minItems": 1, "items": {"type": "string"}},
                    "stance": {"type": "string", "enum": ["bull", "bear", "neutral"]},
                },
            },
        },
        "watch": {"type": "array", "items": {"type": "string"}},
        "risk_flags": {
            "type": "array",
            "items": {
                "type": "object", "required": ["flag", "cites"],
                "properties": {
                    "flag": {"type": "string"},
                    "cites": {"type": "array", "minItems": 1, "items": {"type": "string"}},
                    "severity": {"type": "string", "enum": ["high", "medium", "low"]},
                },
            },
        },
    },
}

CRITIC_SPEC = {
    "type": "object",
    "required": ["challenges", "verdict"],
    "properties": {
        "challenges": {
            "type": "array",
            "items": {
                "type": "object", "required": ["target", "reason", "cites"],
                "properties": {
                    "target": {"type": "string"},
                    "reason": {"type": "string"},
                    "cites": {"type": "array", "minItems": 1, "items": {"type": "string"}},
                    "severity": {"type": "string", "enum": ["high", "medium", "low"]},
                },
            },
        },
        "verdict": {"type": "string", "enum": ["agree", "dissent"]},
        "risk_escalation": {"type": "string", "enum": ["none", "medium", "high"]},
        "confidence_cut": {"type": "integer", "minimum": 0, "maximum": 20},
        "note": {"type": "string"},
    },
}
