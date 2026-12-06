"""Worker configuration from the environment (secrets never live in the repo)."""

from __future__ import annotations

import os
import socket
from dataclasses import dataclass, field


def _req(name: str) -> str:
    v = os.environ.get(name, "")
    if not v:
        raise RuntimeError(f"{name} is required")
    return v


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
    extra: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_env(cls) -> Config:
        return cls(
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
        )
