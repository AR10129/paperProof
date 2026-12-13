"""Worker configuration from the environment (secrets never live in the repo)."""

from __future__ import annotations

import os
import socket
from dataclasses import dataclass, field
from decimal import Decimal

from paperproof_worker.llm import LLMClient
from paperproof_worker.llm.metered import Price
from paperproof_worker.stages.base import ProcessingConfig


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
    otlp_enabled: bool = False
    proc: ProcessingConfig = field(default_factory=ProcessingConfig)
    rlimit_as_mb: int = 6144
    llm_base_url: str = ""
    llm_api_key: str = field(default="", repr=False)
    llm_price: Price | None = None

    def llm_client(self) -> LLMClient | None:
        if self.proc.extractor != "llm":
            return None
        from paperproof_worker.llm.openai_compat import OpenAICompatClient

        return OpenAICompatClient(self.llm_base_url, self.llm_api_key or None)

    @classmethod
    def from_env(cls) -> Config:
        extractor = os.environ.get("PP_EXTRACTOR", "rules")
        if extractor not in ("rules", "llm"):
            raise RuntimeError(f"PP_EXTRACTOR must be rules or llm, not {extractor!r}")
        use_llm, price = extractor == "llm", None
        if use_llm:  # without a price the per-document cost limit cannot work
            price = Price(Decimal(_req("PP_LLM_USD_PER_MTOK_IN")), Decimal(_req("PP_LLM_USD_PER_MTOK_OUT")))
        return cls(
            llm_base_url=_req("PP_LLM_BASE_URL") if use_llm else "",
            llm_api_key=os.environ.get("PP_LLM_API_KEY", ""),
            llm_price=price,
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
                llm_model=_req("PP_LLM_MODEL") if use_llm else "",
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
