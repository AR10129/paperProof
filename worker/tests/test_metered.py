from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from paperproof_worker.llm.base import LLMError, LLMRequest, LLMResponse
from paperproof_worker.llm.metered import MeteredClient, Price

PRICE = Price(Decimal(1), Decimal(10))  # USD per million tokens


class Server:
    provider = "test"

    def __init__(self, tokens: tuple[int | None, int | None]) -> None:
        self.tokens, self.calls = tokens, 0

    def complete(self, req: LLMRequest, retry: bool = False) -> LLMResponse:
        self.calls += 1
        return LLMResponse("{}", "m-1", "stop", *self.tokens, latency_ms=5)


def request(**kw: Any) -> LLMRequest:
    base: dict[str, Any] = {
        "purpose": "extract", "model": "m", "system": "s" * 500, "user": "u" * 500, "schema": {},
        "prompt_version": "p1", "schema_version": "s1", "max_tokens": 1000,
    }  # fmt: skip
    return LLMRequest(**(base | kw))


def test_a_call_that_could_pass_the_limit_is_never_made() -> None:
    server = Server((100, 100))
    client = MeteredClient(server, PRICE, Decimal("0.0105"))  # the worst case is just over 0.011
    with pytest.raises(LLMError) as e:
        client.complete(request())
    assert e.value.code == "budget_exceeded"
    assert (server.calls, client.spent, client.calls) == (0, 0, [])


def test_spending_adds_up_until_the_limit() -> None:
    server = Server((200, 900))  # 0.0092 each
    client = MeteredClient(server, PRICE, Decimal("0.025"))
    client.complete(request())
    client.complete(request())
    assert client.spent == Decimal("0.0184")
    with pytest.raises(LLMError):
        client.complete(request())
    assert server.calls == 2
    assert [c["cost_usd"] for c in client.calls] == [Decimal("0.0092")] * 2


def test_unreported_usage_is_charged_the_worst_case() -> None:
    client = MeteredClient(Server((None, None)), PRICE, Decimal(1))
    client.complete(request())
    assert client.spent >= PRICE.cost(1000, 1000)
    assert client.calls[0]["input_tokens"] is None
