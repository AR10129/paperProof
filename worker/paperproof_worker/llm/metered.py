"""Spending cap and call log around any client (EDGE_CASES #25)."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any

from paperproof_worker.llm.base import LLMClient, LLMError, LLMRequest, LLMResponse


@dataclass(frozen=True)
class Price:
    """USD per million tokens. A self-hosted model costs 0, stated explicitly."""

    input: Decimal
    output: Decimal

    def cost(self, tokens_in: int, tokens_out: int) -> Decimal:
        return (self.input * tokens_in + self.output * tokens_out) / 1_000_000


@dataclass
class MeteredClient:
    inner: LLMClient
    price: Price
    budget_usd: Decimal
    spent: Decimal = Decimal(0)
    calls: list[dict[str, Any]] = field(default_factory=list)

    @property
    def provider(self) -> str:
        return self.inner.provider

    @staticmethod
    def _most_input(req: LLMRequest) -> int:
        # A token is at least one byte, so this can only be too high.
        return len((req.system + req.user + str(req.schema)).encode())

    def complete(self, req: LLMRequest, retry: bool = False) -> LLMResponse:
        worst = self.price.cost(self._most_input(req), req.max_tokens)
        if self.spent + worst > self.budget_usd:
            raise LLMError(
                "budget_exceeded",
                f"a call may cost up to ${worst:.4f}; ${self.spent:.4f} of ${self.budget_usd:.4f} is spent",
            )
        r = self.inner.complete(req, retry)
        # A server that does not report usage is charged the worst case, never nothing.
        known = r.input_tokens is not None and r.output_tokens is not None
        cost = self.price.cost(r.input_tokens or 0, r.output_tokens or 0) if known else worst
        self.spent += cost
        self.calls.append(
            {
                "purpose": req.purpose,
                "provider": self.provider,
                "model": req.model,
                "model_version": r.model_version,
                "prompt_version": req.prompt_version,
                "schema_version": req.schema_version,
                "params": req.params,
                "input_tokens": r.input_tokens,
                "output_tokens": r.output_tokens,
                "latency_ms": r.latency_ms,
                "cost_usd": cost,
                "stop_reason": r.stop_reason,
                "request_hash": req.hash(),
            }
        )
        return replace(r, cost_usd=float(cost))
