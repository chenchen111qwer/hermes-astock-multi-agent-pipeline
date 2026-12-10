# -*- coding: utf-8 -*-
"""LLM 配置解析（不依赖第三方库）。

优先级：项目根 .env → 进程环境变量 → Hermes 的 .env（$HERMES_HOME 或 ~/.hermes）。
只读取、不打印密钥；任何日志里都只出现 "key_set: true/false"。
"""
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

DEFAULTS = {
    "enabled": True,
    "provider": "deepseek",
    "model": "deepseek-chat",
    "base_url": "https://api.deepseek.com/v1",
    "api_key_env": "DEEPSEEK_API_KEY",
    "temperature": 0.2,
    "max_tokens": 1500,
    "timeout": 90,
    "concurrency": 3,
    "cache": True,
    "key_from_hermes": True,
    "max_calls_per_run": 12,
}


def _read_env_file(path, key):
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                if k.strip() == key:
                    return v.strip().strip('"').strip("'")
    except OSError:
        return None
    return None


def _hermes_home():
    return os.environ.get("HERMES_HOME") or os.path.join(os.path.expanduser("~"), ".hermes")


def resolve_key(cfg):
    """返回 (key, 来源)。来源字符串会写进审计日志，方便排查"到底用的谁的 key"。"""
    name = cfg.get("api_key_env") or "DEEPSEEK_API_KEY"
    if os.environ.get(name):
        return os.environ[name], "env"
    v = _read_env_file(os.path.join(ROOT, ".env"), name)
    if v:
        return v, "project.env"
    if cfg.get("key_from_hermes", True):
        v = _read_env_file(os.path.join(_hermes_home(), ".env"), name)
        if v:
            return v, "hermes.env"
    return None, "missing"


def load(overrides=None):
    """watchlist.json 里的 llm 段 → 配置字典（含 key）。"""
    cfg = dict(DEFAULTS)
    try:
        with open(os.path.join(ROOT, "watchlist.json"), "r", encoding="utf-8") as f:
            cfg.update((json.load(f) or {}).get("llm") or {})
    except Exception:  # noqa: BLE001
        pass
    if overrides:
        cfg.update({k: v for k, v in overrides.items() if v is not None})
    key, src = resolve_key(cfg)
    cfg["api_key"] = key
    cfg["key_source"] = src
    cfg["available"] = bool(cfg.get("enabled")) and bool(key)
    return cfg


def describe(cfg):
    """给审计/页面看的配置摘要（永不包含密钥）。"""
    return {
        "enabled": bool(cfg.get("enabled")),
        "available": bool(cfg.get("available")),
        "provider": cfg.get("provider"),
        "model": cfg.get("model"),
        "key_source": cfg.get("key_source"),
        "key_set": bool(cfg.get("api_key")),
        "cache": bool(cfg.get("cache")),
    }
