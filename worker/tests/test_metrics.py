"""What the dashboards are drawn from. The numbers must add up, and name nobody."""

from __future__ import annotations

from decimal import Decimal

import pytest
from opentelemetry.sdk.metrics.export import InMemoryMetricReader

from paperproof_worker import metrics

READER = InMemoryMetricReader()


@pytest.fixture(scope="module", autouse=True)
def _provider():
    provider = metrics.setup("w1", READER)  # the global provider can be set once per process
    yield
    provider.shutdown()


def points() -> dict[tuple[str, tuple[tuple[str, object], ...]], object]:
    data = READER.get_metrics_data()
    assert data is not None
    return {
        (m.name, tuple(sorted(p.attributes.items()))): p
        for r in data.resource_metrics
        for s in r.scope_metrics
        for m in s.metrics
        for p in m.data.data_points
    }


def test_numbers() -> None:
    metrics.start_at_zero(["parse"])
    seen = points()
    assert seen["pp.jobs", (("outcome", "dead"), ("type", "parse"))].value == 0  # visible before it happens

    metrics.job_done("parse", "succeeded", 12.0, {"pages": 4, "ocr_pages": [1, 2, 3, 4]})
    metrics.job_done("parse", "succeeded", 3.0, {"pages": 2, "ocr_pages": []})
    metrics.job_done("parse", "succeeded", 1.0, {"pages": 0, "ocr_pages": []})
    metrics.job_done("parse", "retried", 1.0)
    metrics.job_done(
        "score", "succeeded", 0.1, {"fields": {"invoice": {"needs_review": 7, "auto_accepted": 2}}}
    )
    metrics.document_done("needs_review", 40.0)
    call = {"model": "m", "input_tokens": 100, "output_tokens": None, "cost_usd": Decimal("0.25")}
    metrics.llm_calls([call, call])

    seen = points()
    assert seen["pp.jobs", (("outcome", "succeeded"), ("type", "parse"))].value == 3
    assert seen["pp.jobs", (("outcome", "retried"), ("type", "parse"))].value == 1
    assert seen["pp.pages", (("kind", "scanned"),)].value == 4
    page = seen["pp.page.duration", (("kind", "scanned"),)]
    assert (page.sum, page.count) == (3.0, 1)
    assert seen["pp.page.duration", (("kind", "native"),)].sum == 1.5
    assert seen["pp.fields", (("doc_type", "invoice"), ("route", "needs_review"))].value == 7
    assert seen["pp.documents", (("status", "needs_review"),)].value == 1
    assert seen["pp.llm.tokens", (("direction", "input"), ("model", "m"))].value == 200
    assert seen["pp.llm.cost.usd", (("model", "m"),)].value == pytest.approx(0.5)
    # Long jobs must not all fall into the last bucket.
    assert max(seen["pp.job.duration", (("type", "parse"),)].explicit_bounds) == 3600
