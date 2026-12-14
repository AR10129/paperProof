"""Worker configuration from the environment (secrets never live in the repo)."""

from __future__ import annotations

import os
import socket
from dataclasses import dataclass, field
from decimal import Decimal

from paperproof_worker.llm.metered import Price
from paperproof_worker.stages.base import LLMBackend, ProcessingConfig


def _req(name: str) -> str:
    v = os.environ.get(name, "")
    if not v:
        raise RuntimeError(f"{name} is required")
    return v


def _parser(name: str) -> str:
    """Fail at startup, not per job, on an unknown PP_PARSER or a bad parser option."""
    from paperproof_worker.parse.versions import ADAPTERS, docling_table_mode  # light imports

    if name not in ADAPTERS:
        raise RuntimeError(f"PP_PARSER={name!r} is not a known parser (known: {', '.join(ADAPTERS)})")
    if name == "docling":
        try:
            docling_table_mode()
        except ValueError as e:
            raise RuntimeError(str(e)) from e
    return name


@dataclass(frozen=True)
class LLMServer:
    base_url: str
    model: str
    price: Price
    api_key: str = field(default="", repr=False)
    timeout_s: float = 600


def _llm_servers() -> dict[str, LLMServer]:
    """PP_LLM_*: a hosted model. PP_SELFHOST_LLM_*: one on our own machines, at no price per token."""
    out: dict[str, LLMServer] = {}
    if os.environ.get("PP_LLM_BASE_URL"):  # without a price the per-document cost limit cannot work
        price = Price(Decimal(_req("PP_LLM_USD_PER_MTOK_IN")), Decimal(_req("PP_LLM_USD_PER_MTOK_OUT")))
        out["hosted"] = LLMServer(
            _req("PP_LLM_BASE_URL"), _req("PP_LLM_MODEL"), price, os.environ.get("PP_LLM_API_KEY", "")
        )
    if os.environ.get("PP_SELFHOST_LLM_BASE_URL"):
        out["selfhost"] = LLMServer(
            _req("PP_SELFHOST_LLM_BASE_URL"),
            _req("PP_SELFHOST_LLM_MODEL"),
            Price(Decimal(0), Decimal(0)),
            os.environ.get("PP_SELFHOST_LLM_API_KEY", ""),
            float(os.environ.get("PP_SELFHOST_LLM_TIMEOUT_S") or 1800),  # slow on a CPU
        )
    if not out:
        raise RuntimeError("PP_EXTRACTOR=llm needs PP_LLM_BASE_URL or PP_SELFHOST_LLM_BASE_URL")
    return out


@dataclass(frozen=True)
class Config:
    database_url: str
    s3_endpoint: str
    s3_access_key: str
    s3_secret_key: str
    s3_bucket: str
    worker_id: str
    job_types: tuple[str, ...]
    poll_interval_s: float = 2.0
    heartbeat_interval_s: float = 30.0
    reap_interval_s: float = 30.0
    expiry_interval_s: float = 600.0
    otlp_enabled: bool = False
    proc: ProcessingConfig = field(default_factory=ProcessingConfig)
    rlimit_as_mb: int = 6144
    llm: dict[str, LLMServer] = field(default_factory=dict)  # by backend name

    def llm_backends(self) -> dict[str, LLMBackend]:
        from paperproof_worker.llm.openai_compat import OpenAICompatClient

        return {
            name: LLMBackend(
                OpenAICompatClient(s.base_url, s.api_key or None, s.timeout_s, name), s.model, s.price
            )
            for name, s in self.llm.items()
        }

    @classmethod
    def from_env(cls) -> Config:
        extractor = os.environ.get("PP_EXTRACTOR", "rules")
        if extractor not in ("rules", "llm"):
            raise RuntimeError(f"PP_EXTRACTOR must be rules or llm, not {extractor!r}")
        return cls(
            llm=_llm_servers() if extractor == "llm" else {},
            database_url=_req("PP_DATABASE_URL"),
            s3_endpoint=_req("PP_S3_ENDPOINT_URL"),
            s3_access_key=_req("PP_S3_ACCESS_KEY"),
            s3_secret_key=_req("PP_S3_SECRET_KEY"),
            s3_bucket=os.environ.get("PP_S3_BUCKET", "paperproof"),
            worker_id=os.environ.get("PP_WORKER_ID") or f"{socket.gethostname()}-{os.getpid()}",
            job_types=tuple(
                t.strip() for t in os.environ.get("PP_JOB_TYPES", "preflight").split(",") if t.strip()
            ),
            poll_interval_s=float(os.environ.get("PP_POLL_INTERVAL_S", "2")),
            otlp_enabled=bool(os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT")),
            proc=ProcessingConfig(
                parser=_parser(os.environ.get("PP_PARSER", "docling")),
                extractor=extractor,
                scratch_dir=os.environ.get("PP_SCRATCH_DIR") or None,
                max_pages=int(os.environ.get("PP_MAX_PAGES", "500")),
                preflight_timeout_s=float(os.environ.get("PP_PREFLIGHT_TIMEOUT_S", "600")),
                parse_timeout_per_page_s=float(os.environ.get("PP_PARSE_TIMEOUT_PER_PAGE_S", "30")),
                parse_timeout_max_s=float(os.environ.get("PP_PARSE_TIMEOUT_MAX_S", "3600")),
                supported_languages=tuple(
                    x.strip() for x in os.environ.get("PP_SUPPORTED_LANGUAGES", "en").split(",") if x.strip()
                ),
            ),
            rlimit_as_mb=int(os.environ.get("PP_CHILD_RLIMIT_AS_MB", "6144")),
        )
