"""OpenTelemetry setup. Jobs carry the api's traceparent so the worker continues
the same trace (one trace per document across services)."""

from __future__ import annotations

from opentelemetry import context as otel_context
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

from paperproof_worker import __version__

_propagator = TraceContextTextMapPropagator()


def setup(export: bool) -> TracerProvider:
    provider = TracerProvider(
        resource=Resource.create({"service.name": "worker", "service.version": __version__})
    )
    if export:
        # Endpoint etc. from standard OTEL_EXPORTER_OTLP_* env vars.
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(), schedule_delay_millis=2000))
    trace.set_tracer_provider(provider)
    return provider


def context_from_traceparent(traceparent: str | None) -> otel_context.Context:
    if not traceparent:
        return otel_context.Context()
    return _propagator.extract({"traceparent": traceparent})


def tracer() -> trace.Tracer:
    return trace.get_tracer("paperproof.worker", __version__)
