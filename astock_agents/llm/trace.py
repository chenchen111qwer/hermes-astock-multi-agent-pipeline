# -*- coding: utf-8 -*-
"""LLM 调用审计：每次调用一行 JSONL，落 logs/llm/YYYY-MM-DD.jsonl。

审计里绝不写入密钥，只写 key_source（env / project.env / hermes.env）。
"""
import json
import os
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LOG_DIR = os.path.join(ROOT, "logs", "llm")


def _path():
    return os.path.join(LOG_DIR, time.strftime("%Y-%m-%d") + ".jsonl")


def record(**fields):
    os.makedirs(LOG_DIR, exist_ok=True)
    row = {"ts": time.strftime("%Y-%m-%d %H:%M:%S")}
    row.update(fields)
    try:
        with open(_path(), "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass
    return row


def tail(n=20):
    p = _path()
    if not os.path.exists(p):
        return []
    try:
        with open(p, "r", encoding="utf-8") as f:
            lines = f.read().splitlines()[-n:]
        return [json.loads(x) for x in lines if x.strip()]
    except Exception:  # noqa: BLE001
        return []
