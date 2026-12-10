# -*- coding: utf-8 -*-
"""OpenAI 兼容的极简 LLM 客户端（纯 urllib，不引入 SDK）。

设计要点：
* transport 可注入 —— 测试时用假传输，完全离线，不需要 mock 网络。
* 失败只抛 LLMError，由编排层决定降级，不让一次网络抖动拖垮整条流水线。
* 用量/耗时都回传，供审计与预算控制。
"""
import json
import time
import urllib.error
import urllib.request


class LLMError(Exception):
    def __init__(self, msg, status=None, retryable=False):
        super().__init__(msg)
        self.status = status
        self.retryable = retryable


def _default_transport(url, headers, body, timeout):
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:300]
        raise LLMError(f"HTTP {e.code}: {detail}", status=e.code,
                       retryable=e.code in (429, 500, 502, 503, 504)) from e
    except Exception as e:  # noqa: BLE001
        raise LLMError(f"{type(e).__name__}: {e}", retryable=True) from e


class Client:
    def __init__(self, cfg, transport=None):
        self.cfg = cfg
        self.transport = transport or _default_transport
        self.calls = 0
        self.tokens = 0

    def _url(self):
        base = (self.cfg.get("base_url") or "").rstrip("/")
        return base + "/chat/completions"

    def chat(self, messages, max_tokens=None, temperature=None, json_mode=True):
        key = self.cfg.get("api_key")
        if not key:
            raise LLMError("缺少 API key", retryable=False)
        if self.calls >= int(self.cfg.get("max_calls_per_run") or 12):
            raise LLMError("本次运行 LLM 调用已达上限", retryable=False)

        payload = {
            "model": self.cfg.get("model"),
            "messages": messages,
            "temperature": float(self.cfg.get("temperature", 0.2) if temperature is None else temperature),
            "max_tokens": int(max_tokens or self.cfg.get("max_tokens") or 900),
            "stream": False,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {key}"}
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        timeout = float(self.cfg.get("timeout") or 90)

        last = None
        for attempt in range(3):
            t0 = time.time()
            try:
                status, text = self.transport(self._url(), headers, body, timeout)
                data = json.loads(text)
                usage = data.get("usage") or {}
                msg = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
                finish = ((data.get("choices") or [{}])[0] or {}).get("finish_reason")
                if not msg.strip():
                    raise LLMError(f"模型返回空内容（finish_reason={finish}）", retryable=True)
                self.calls += 1
                self.tokens += int(usage.get("total_tokens") or 0)
                return {
                    "text": msg,
                    "usage": usage,
                    "finish_reason": finish,
                    "latency_ms": int((time.time() - t0) * 1000),
                    "model": data.get("model") or self.cfg.get("model"),
                    "attempts": attempt + 1,
                }
            except LLMError as e:
                last = e
                if not e.retryable:
                    raise
            except Exception as e:  # noqa: BLE001
                last = LLMError(f"{type(e).__name__}: {e}", retryable=True)
            time.sleep(0.8 * (attempt + 1))
        raise last or LLMError("未知失败")
