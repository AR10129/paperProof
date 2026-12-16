"""Numbers for the dashboards, sent to the collector every 15 s. Counts and times only: no names, no
text, no tenant. What is waiting right now is counted in the database, by the api (`service_stats`)."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from opentelemetry import metrics
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import MetricReader, PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource

from paperproof_worker import __version__
from paperproof_worker.extract.types import DOC_TYPES

INTERVAL_MS = 15_000
OUTCOMES = ("succeeded", "retried", "failed", "dead")
JOB_S = (0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 20, 30, 45, 60, 90, 120, 180, 300, 600, 1200, 3600)
PAGE_S = (0.5, 1, 2, 3, 4, 5, 7.5, 10, 15, 20, 30, 45, 60, 90)

_m = metrics.get_meter("paperproof.worker", __version__)
jobs = _m.create_counter("pp.jobs", description="Runs of a stage, by how they ended.")
job_seconds = _m.create_histogram(
    "pp.job.duration", "s", "Time of one run of a stage.", explicit_bucket_boundaries_advisory=JOB_S
)
expired = _m.create_counter("pp.jobs.expired", description="Jobs whose worker died or lost its lease.")
documents = _m.create_counter("pp.documents", description="Documents that came out of the pipeline.")
document_seconds = _m.create_histogram(
    "pp.document.duration",
    "s",
    "From upload to result, waiting included.",
    explicit_bucket_boundaries_advisory=JOB_S,
)
pages = _m.create_counter("pp.pages", description="Pages read.")
page_seconds = _m.create_histogram(
    "pp.page.duration",
    "s",
    "Time to read one page: the parse stage divided by its pages.",
    explicit_bucket_boundaries_advisory=PAGE_S,
)
fields = _m.create_counter("pp.fields", description="Fields, by where they went.")
llm_tokens = _m.create_counter("pp.llm.tokens", description="Tokens sent to and received from a model.")
llm_cost = _m.create_counter("pp.llm.cost.usd", description="Paid for language models, in US dollars.")


def setup(worker_id: str, reader: MetricReader | None = None) -> MeterProvider:
    if reader is None:
        # Endpoint etc. from standard OTEL_EXPORTER_OTLP_* env vars.
        from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter

        reader = PeriodicExportingMetricReader(OTLPMetricExporter(), export_interval_millis=INTERVAL_MS)
    # The instance keeps the series of two workers apart.
    resource = Resource.create(
        {"service.name": "worker", "service.version": __version__, "service.instance.id": worker_id}
    )
    provider = MeterProvider([reader], resource)
    metrics.set_meter_provider(provider)
    return provider


def start_at_zero(job_types: Iterable[str]) -> None:
    """A series that appears with its first event hides that event from rate() and increase()."""
    expired.add(0)
    for t in job_types:
        for o in OUTCOMES:
            jobs.add(0, {"type": t, "outcome": o})
        if t == "parse":
            for kind in ("native", "scanned", "mixed"):
                pages.add(0, {"kind": kind})
        if t == "score":
            for status in ("needs_review", "finalized"):
                documents.add(0, {"status": status})
            for doc_type in DOC_TYPES:
                for route in ("needs_review", "auto_accepted"):
                    fields.add(0, {"doc_type": doc_type, "route": route})


def job_done(job_type: str, outcome: str, seconds: float, output: dict[str, Any] | None = None) -> None:
    jobs.add(1, {"type": job_type, "outcome": outcome})
    job_seconds.record(seconds, {"type": job_type})
    if not output:
        return
    if job_type == "parse" and output["pages"]:
        n, ocr = output["pages"], len(output["ocr_pages"])
        kind = {"kind": "native" if ocr == 0 else "scanned" if ocr == n else "mixed"}
        pages.add(n, kind)
        page_seconds.record(seconds / n, kind)
    if job_type == "score":
        for doc_type, routes in output["fields"].items():
            for route, count in routes.items():
                fields.add(count, {"doc_type": doc_type, "route": route})


def document_done(status: str, seconds: float) -> None:
    documents.add(1, {"status": status})
    document_seconds.record(seconds, {"status": status})


def llm_calls(calls: list[dict[str, Any]]) -> None:
    for c in calls:
        model = {"model": c["model"]}
        llm_tokens.add(c["input_tokens"] or 0, {**model, "direction": "input"})
        llm_tokens.add(c["output_tokens"] or 0, {**model, "direction": "output"})
        llm_cost.add(float(c["cost_usd"]), model)
