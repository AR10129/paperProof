"""A scripted client for tests, smoke runs and load tests. Never used for accuracy numbers."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from paperproof_worker.llm.base import LLMRequest, LLMResponse


def empty_answer(schema: dict[str, Any]) -> Any:
    """The smallest valid answer: every field not_found, every list empty."""
    if "enum" in schema:
        return "not_found" if "not_found" in schema["enum"] else schema["enum"][0]
    t = schema.get("type")
    if isinstance(t, list):
        return None if "null" in t else empty_answer({**schema, "type": t[0]})
    if t == "object":
        return {k: empty_answer(schema["properties"][k]) for k in schema.get("required", [])}
    return {"array": [], "string": "", "integer": 0, "number": 0, "boolean": False}.get(str(t))


class FakeClient:
    provider = "fake"

    def __init__(self, answer: Callable[[LLMRequest], Any] | None = None):
        self._answer = answer or (lambda req: empty_answer(req.schema))
        self.requests: list[LLMRequest] = []

    def complete(self, req: LLMRequest, retry: bool = False) -> LLMResponse:
        self.requests.append(req)
        out = self._answer(req)
        if isinstance(out, LLMResponse):
            return out
        text = out if isinstance(out, str) else json.dumps(out)
        return LLMResponse(text, "fake", "end", len(req.user) // 4, len(text) // 4, 0, 0.0)
