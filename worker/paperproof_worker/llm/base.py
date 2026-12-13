"""Provider-agnostic structured completion.

A request is fully described by its content, so its hash identifies the answer: the recording
client replays it, and an eval can be re-scored without calling any model.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

import jsonschema

if TYPE_CHECKING:
    from collections.abc import Sequence


class LLMError(Exception):
    """A call failed. `retryable` says whether the same request may succeed later."""

    def __init__(
        self, code: str, message: str, retryable: bool = False, responses: Sequence[LLMResponse] = ()
    ):
        super().__init__(code, message, retryable)
        self.code, self.message, self.retryable = code, message, retryable
        self.responses = tuple(responses)  # answers received, and paid for, before giving up

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"


class MissingRecording(LLMError):
    def __init__(self, request_hash: str):
        super().__init__("missing_recording", f"no recorded response for {request_hash}")
        self.request_hash = request_hash


@dataclass(frozen=True)
class LLMRequest:
    purpose: str  # classify | extract | reduce | answer | selfcheck | prelabel
    model: str
    system: str
    user: str
    schema: dict[str, Any]
    schema_version: str
    prompt_version: str
    max_tokens: int = 8192
    params: dict[str, Any] = field(default_factory=dict)  # sampling params actually sent

    def hash(self) -> str:
        body = {
            "purpose": self.purpose,
            "model": self.model,
            "system": self.system,
            "user": self.user,
            "schema": self.schema,
            "schema_version": self.schema_version,
            "prompt_version": self.prompt_version,
            "max_tokens": self.max_tokens,
            "params": self.params,
        }
        return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


@dataclass(frozen=True)
class LLMResponse:
    text: str
    model_version: str | None
    stop_reason: str
    input_tokens: int | None
    output_tokens: int | None
    latency_ms: int
    cost_usd: float | None = None  # None: unknown, never reported as free
    replayed: bool = False


class LLMClient(Protocol):
    @property
    def provider(self) -> str: ...

    def complete(self, req: LLMRequest, retry: bool = False) -> LLMResponse:
        """`retry`: the previous answer was unusable, so do not serve it again from a store."""
        ...


def usage(calls: Sequence[LLMResponse]) -> dict[str, Any]:
    """Totals over every attempt, rejected ones included."""
    costs = [c.cost_usd for c in calls]
    return {
        "calls": len(calls),
        "input_tokens": sum(c.input_tokens or 0 for c in calls),
        "output_tokens": sum(c.output_tokens or 0 for c in calls),
        "llm_latency_ms": sum(c.latency_ms for c in calls),
        # One unknown price makes the total unknown.
        "cost_usd": None if any(c is None for c in costs) else sum(c for c in costs if c is not None),
        "model_version": calls[-1].model_version if calls else None,
    }


def complete_validated(
    client: LLMClient, req: LLMRequest, max_retries: int = 2
) -> tuple[dict[str, Any], list[LLMResponse]]:
    """Call until the answer is valid for the schema, at most 1 + max_retries times.

    Returns the parsed answer and every response, so failed attempts are still accounted for.
    The answer is re-validated here even when the provider promises to enforce the schema.
    """
    validator = jsonschema.Draft202012Validator(req.schema)
    responses: list[LLMResponse] = []
    problem = ""
    for attempt in range(1 + max_retries):
        resp = client.complete(req, retry=attempt > 0)
        responses.append(resp)
        if resp.stop_reason == "refusal":
            problem = "the model refused"
        elif resp.stop_reason == "max_tokens":
            problem = "the answer was cut off at max_tokens"
        else:
            try:
                data = json.loads(resp.text)
            except json.JSONDecodeError as e:
                problem = f"invalid JSON: {e}"
            else:
                err = jsonschema.exceptions.best_match(validator.iter_errors(data))
                if err is None:
                    return data, responses
                problem = f"schema violation at {err.json_path}: {err.message[:200]}"
        if resp.replayed:  # a recording gives the same answer every time
            break
    raise LLMError("invalid_output", f"{problem} (after {len(responses)} attempts)", responses=responses)
