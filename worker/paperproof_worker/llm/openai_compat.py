"""Any server with an OpenAI-compatible /chat/completions: vLLM, Ollama, hosted open models."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any

from paperproof_worker.llm.base import LLMError, LLMRequest, LLMResponse

STOP = {"stop": "end", "length": "max_tokens", "content_filter": "refusal"}


def chat_body(req: LLMRequest) -> dict[str, Any]:
    return {
        "model": req.model,
        "messages": [{"role": "system", "content": req.system}, {"role": "user", "content": req.user}],
        "max_tokens": req.max_tokens,
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": req.purpose, "strict": True, "schema": req.schema},
        },
        **req.params,
    }


def parse_chat(body: dict[str, Any], latency_ms: int) -> LLMResponse:
    try:
        choice = body["choices"][0]
        message = choice["message"]
    except (KeyError, IndexError, TypeError) as e:
        raise LLMError("bad_response", f"not a chat completion: {str(body)[:200]}") from e
    usage = body.get("usage") or {}
    finish = str(choice.get("finish_reason"))
    return LLMResponse(
        text=message.get("content") or "",
        model_version=body.get("model"),
        stop_reason="refusal" if message.get("refusal") else STOP.get(finish, finish),
        input_tokens=usage.get("prompt_tokens"),
        output_tokens=usage.get("completion_tokens"),
        latency_ms=latency_ms,
    )


class OpenAICompatClient:
    def __init__(
        self,
        base_url: str,
        api_key: str | None = None,
        timeout_s: float = 600,
        provider: str = "openai_compat",
    ):
        if not base_url.startswith(("http://", "https://")):
            raise ValueError("base_url must be http(s)")
        self.url = base_url.rstrip("/") + "/chat/completions"
        self._key = api_key
        self.timeout_s = timeout_s
        self.provider = provider

    def complete(self, req: LLMRequest, retry: bool = False) -> LLMResponse:
        headers = {"Content-Type": "application/json"}
        if self._key:
            headers["Authorization"] = f"Bearer {self._key}"
        http = urllib.request.Request(  # noqa: S310 - scheme checked in __init__
            self.url, json.dumps(chat_body(req)).encode(), headers
        )
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(http, timeout=self.timeout_s) as r:  # noqa: S310
                body = json.loads(r.read())
        except urllib.error.HTTPError as e:
            detail = e.read(500).decode("utf-8", "replace")
            raise LLMError(f"http_{e.code}", detail, e.code == 429 or e.code >= 500) from e
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            raise LLMError("unreachable", str(e), True) from e
        except json.JSONDecodeError as e:
            raise LLMError("bad_response", "the server did not return JSON", True) from e
        return parse_chat(body, round((time.perf_counter() - t0) * 1000))
