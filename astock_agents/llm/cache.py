# -*- coding: utf-8 -*-
"""内容寻址缓存：同一份 facts + 同一个 prompt 版本 + 同一个模型 → 不重复花钱。

key = sha256(model | prompt_version | role | facts_json | schema_version)
"""
import hashlib
import json
import os
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CACHE_DIR = os.path.join(ROOT, "data", "llm_cache")


def make_key(parts):
    raw = json.dumps(parts, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def get(key):
    p = os.path.join(CACHE_DIR, key[:2], key + ".json")
    if not os.path.exists(p):
        return None
    try:
        with open(p, "r", encoding="utf-8") as f:
            return (json.load(f) or {}).get("output")
    except Exception:  # noqa: BLE001
        return None


def put(key, output, meta=None):
    p = os.path.join(CACHE_DIR, key[:2], key + ".json")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"key": key, "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                   "meta": meta or {}, "output": output}, f, ensure_ascii=False)
    os.replace(tmp, p)


def stats():
    """缓存规模，给页面/日志看。"""
    n = 0
    size = 0
    for root, _dirs, files in os.walk(CACHE_DIR):
        for fn in files:
            if fn.endswith(".json"):
                n += 1
                size += os.path.getsize(os.path.join(root, fn))
    return {"entries": n, "kb": round(size / 1024, 1)}
