# -*- coding: utf-8 -*-
"""混合编排层：规则事实 + LLM 解读/质疑 + 守护 + 单向收紧。

调用链（全部可降级）：

    facts（规则引擎产出，唯一事实来源）
      ├─ 三个分析员并发解读  → guard.verify_analyst（引用 + 数字白名单）
      ├─ 红队 critic 质疑    → guard.verify_critic（证据条数门槛）
      └─ guard.apply_constraints → 只允许更保守（风险↑、置信度↓、决策单向）

任何一环失败都不影响规则结论：`run()` 返回的 AI 块里写明失败原因，上层继续用模板文本。
"""
import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed

from llm import cache, client as llm_client, config as llm_config, guard, prompts, trace

ANALYST_ROLES = ("data", "tech", "fund")
TRACE_VERSION = "hybrid-1"


# ---------------------------------------------------------------- facts
def build_facts(res):
    """从 run() 的结果里抽出给 LLM 的事实包（唯一数字来源）。"""
    meta = res.get("meta") or {}
    q = res.get("QUOTE") or {}
    pm = res.get("AGENT5_PM") or {}
    cal = res.get("CALIBRATION") or {}
    facts = {
        "meta": {
            "symbol": meta.get("symbol"), "name": meta.get("name"), "board": meta.get("board"),
            "data_range": meta.get("data_range"), "bars": meta.get("bars"),
            "sufficiency": meta.get("sufficiency"),
            "data_qc": {"errors": len((meta.get("data_qc") or {}).get("errors") or []),
                        "events": len((meta.get("data_qc") or {}).get("events") or [])},
        },
        "quote": {k: q.get(k) for k in ("price", "pct", "pe_ttm", "pb", "turnover", "volume_ratio",
                                        "amount_wan", "amplitude", "total_cap", "float_cap")},
        "AGENT1_DATA": res.get("AGENT1_DATA"),
        "AGENT2_TECH": res.get("AGENT2_TECH"),
        "AGENT3_FUND": res.get("AGENT3_FUND"),
        "AGENT4_RISK": res.get("AGENT4_RISK"),
        "AGENT5_PM": {
            "DECISION": pm.get("DECISION"), "CONFIDENCE": pm.get("CONFIDENCE"),
            "KEY_FACTORS": pm.get("KEY_FACTORS"), "RISK_WARNING": pm.get("RISK_WARNING"),
            "_AUDIT": pm.get("_AUDIT"),
        },
        "CALIBRATION": {k: cal.get(k) for k in
                        ("percentiles", "vol_level", "momentum", "volume_signal", "regime", "samples")},
    }
    if res.get("_LEVELS"):
        facts["levels"] = res["_LEVELS"]
    return facts


# ---------------------------------------------------------------- 调用
def _critic_facts(facts):
    """红队用的 facts：砍掉冗长的审计链（只留最近 8 行），否则 prompt 太长容易被截断。"""
    f = dict(facts)
    pm = dict(f.get("AGENT5_PM") or {})
    pm["_AUDIT"] = (pm.get("_AUDIT") or [])[-8:]
    f["AGENT5_PM"] = pm
    return f


def _parse_json(text):
    t = (text or "").strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t, flags=re.S)
    try:
        return json.loads(t)
    except Exception:  # noqa: BLE001
        i, j = t.find("{"), t.rfind("}")
        if i >= 0 and j > i:
            return json.loads(t[i:j + 1])
        raise


def _call(client, role, messages, cfg, facts_hash, use_cache, trace_id, max_tokens=None):
    # key 里带 prompt 正文的哈希：改了 prompt 就自动失效，不用手动清缓存
    msg_hash = cache.make_key([m.get("content", "") for m in messages])
    key = cache.make_key([cfg.get("model"), prompts.PROMPT_VERSION, role, facts_hash, msg_hash])
    if use_cache and cfg.get("cache"):
        hit = cache.get(key)
        if hit is not None:
            trace.record(trace_id=trace_id, role=role, model=cfg.get("model"),
                         key_source=cfg.get("key_source"), cache="hit", ok=True,
                         prompt_version=prompts.PROMPT_VERSION)
            return {"output": hit, "cache": True, "latency_ms": 0, "tokens": 0, "error": None}

    err = None
    base_tokens = int(max_tokens or cfg.get("max_tokens") or 1500)
    for attempt in (1, 2):
        try:
            r = client.chat(messages, max_tokens=base_tokens if attempt == 1 else int(base_tokens * 1.6))
            try:
                out = _parse_json(r["text"])
            except Exception as pe:  # noqa: BLE001
                raise RuntimeError(
                    f"JSON 解析失败(finish_reason={r.get('finish_reason')}, "
                    f"chars={len(r.get('text') or '')})：{pe}") from pe
            trace.record(trace_id=trace_id, role=role, model=r.get("model"),
                         key_source=cfg.get("key_source"), cache="miss", ok=True,
                         latency_ms=r["latency_ms"], tokens=(r.get("usage") or {}).get("total_tokens"),
                         prompt_version=prompts.PROMPT_VERSION, attempt=attempt,
                         finish_reason=r.get("finish_reason"))
            if use_cache and cfg.get("cache"):
                cache.put(key, out, {"role": role, "model": cfg.get("model"),
                                     "prompt_version": prompts.PROMPT_VERSION})
            return {"output": out, "cache": False, "latency_ms": r["latency_ms"],
                    "tokens": (r.get("usage") or {}).get("total_tokens"), "error": None}
        except Exception as e:  # noqa: BLE001
            err = f"{type(e).__name__}: {e}"
            if attempt == 1:
                messages = list(messages) + [
                    {"role": "user",
                     "content": f"上一次输出不是合法 JSON（{err}）。请压缩篇幅后重发："
                                "points 最多 2 条、每条 claim ≤40 字、watch ≤1 条、risk_flags ≤1 条，"
                                "只输出一个 JSON 对象，不要任何其他文字。"}]
            else:
                trace.record(trace_id=trace_id, role=role, model=cfg.get("model"),
                             key_source=cfg.get("key_source"), cache="miss", ok=False,
                             error=err, prompt_version=prompts.PROMPT_VERSION)
    return {"output": None, "cache": False, "latency_ms": 0, "tokens": 0, "error": err}


# ---------------------------------------------------------------- 主流程
def run(res, cfg=None, client=None, use_cache=True, trace_id=""):
    """返回 AI 块；不改动 res。上层用 ai['constraints'] 自行决定是否收紧。"""
    cfg = cfg or llm_config.load()
    if not cfg.get("available"):
        return {"enabled": False, "available": False,
                "reason": ("LLM 未配置 API key" if cfg.get("enabled") else "LLM 已在配置中关闭"),
                "config": llm_config.describe(cfg)}

    facts = build_facts(res)
    facts_hash = cache.make_key(facts)
    whitelist = guard.number_whitelist(facts)
    cli = client or llm_client.Client(cfg)
    trace_id = trace_id or cache.make_key([facts_hash, "trace"])[:12]
    workers = max(1, min(int(cfg.get("concurrency") or 3), len(ANALYST_ROLES)))

    results, rejected = {}, []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {
            pool.submit(_call, cli, role, prompts.analyst_messages(role, facts), cfg,
                        facts_hash, use_cache, trace_id): role
            for role in ANALYST_ROLES
        }
        for fut in as_completed(futs):
            role = futs[fut]
            try:
                results[role] = fut.result()
            except Exception as e:  # noqa: BLE001
                results[role] = {"output": None, "cache": False, "latency_ms": 0,
                                 "tokens": 0, "error": f"{type(e).__name__}: {e}"}

    analysts, ok_outputs = [], {}
    for role in ANALYST_ROLES:
        r = results[role]
        if not r.get("output"):
            analysts.append({"role": role, "ok": False, "error": r.get("error"),
                             "cache": r.get("cache"), "points": [], "flags": [], "watch": []})
            continue
        v = guard.verify_analyst(r["output"], facts, whitelist)
        if v["ok"]:
            ok_outputs[role] = {
                "role": role, "summary": r["output"].get("summary"),
                "points": v["items"], "watch": r["output"].get("watch") or [],
                "risk_flags": v.get("flags") or [],
            }
        else:
            rejected.append({"role": role, "errors": v["errors"], "dropped": v["dropped"]})
        analysts.append({
            "role": role, "ok": v["ok"], "summary": (r["output"] or {}).get("summary"),
            "points": v["items"], "flags": v.get("flags") or [],
            "watch": (r["output"] or {}).get("watch") or [],
            "dropped": v["dropped"], "errors": v["errors"],
            "cache": r.get("cache"), "latency_ms": r.get("latency_ms"), "tokens": r.get("tokens"),
            "error": r.get("error"),
        })

    critic, cons = None, None
    if ok_outputs:
        c = _call(cli, "critic", prompts.critic_messages(_critic_facts(facts), ok_outputs), cfg,
                  facts_hash, use_cache, trace_id, max_tokens=1200)
        if c.get("output"):
            cv = guard.verify_critic(c["output"], facts, whitelist)
            cites = [x for ch in cv["challenges"] for x in ch["cites"]]
            pm = res.get("AGENT5_PM") or {}
            cons = guard.apply_constraints(
                pm.get("DECISION"), pm.get("CONFIDENCE"),
                (res.get("AGENT4_RISK") or {}).get("RISK_LEVEL") or "中",
                cv["escalation"], cv["cut"], cites)
            critic = {"ok": True, "challenges": cv["challenges"], "verdict": cv["verdict"],
                      "escalation": cv["escalation"], "cut": cv["cut"],
                      "note": (c["output"] or {}).get("note"), "errors": cv["errors"],
                      "dropped": cv["dropped"], "cache": c.get("cache"),
                      "latency_ms": c.get("latency_ms")}
        else:
            critic = {"ok": False, "error": c.get("error"), "challenges": []}
    else:
        critic = {"ok": False, "error": "没有分析员输出通过校验，跳过红队"}

    total_tokens = sum((a.get("tokens") or 0) for a in analysts) + ((critic or {}).get("tokens") or 0)
    return {
        "enabled": True, "available": True, "trace_id": trace_id,
        "config": llm_config.describe(cfg),
        "prompt_version": prompts.PROMPT_VERSION,
        "cache_hits": sum(1 for a in analysts if a.get("cache")),
        "tokens": total_tokens,
        "latency_ms": sum((a.get("latency_ms") or 0) for a in analysts),
        "analysts": analysts,
        "critic": critic,
        "constraints": cons,
        "guard": {"passed": sum(1 for a in analysts if a.get("ok")),
                  "rejected": rejected,
                  "facts_hash": facts_hash},
    }


def apply_to_result(res, ai):
    """把 AI 的单向收紧落到 res 上（决策/置信度/风险等级 + 审计链 + 风险提示）。返回是否改动。"""
    cons = (ai or {}).get("constraints")
    if not cons or not cons.get("changed"):
        return False
    pm = res.get("AGENT5_PM") or {}
    before = (pm.get("DECISION"), pm.get("CONFIDENCE"))
    pm["DECISION"] = cons["decision"]
    pm["CONFIDENCE"] = cons["confidence"]
    pm["_AUDIT"] = list(pm.get("_AUDIT") or []) + cons["audit"]
    (res.get("AGENT4_RISK") or {})["RISK_LEVEL"] = cons["risk_level"]

    note = f"风险上调至{cons['risk_level']}" if cons["risk_level"] != "低" else ""
    if note:
        w = (pm.get("RISK_WARNING") or "").replace("存在中等风险；", "").replace("存在中等风险", "").strip("； ")
        pm["RISK_WARNING"] = f"AI 复核将{note}；" + w
        pm["REASONING"] = ((pm.get("REASONING") or "")
                           + f"（AI 复核：{note}，决策由 {before[0]} 收紧为 {cons['decision']}）")
    return True
