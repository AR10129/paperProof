import random

import pytest

from paperproof_worker.backoff import CAP_S, delay_seconds
from paperproof_worker.errors import StageError
from paperproof_worker.queue import Job
from paperproof_worker.stages.base import StageContext, idempotency_key
from paperproof_worker.stages.preflight import PreflightStage

# Same inputs as api/internal/queue/queue_test.go TestIdempotencyKeyMatchesWorker.
GO_PARITY_KEY = "feddba572b02050b980995ef877085dd6d3abb3563308299cdaa4b8f559082d3"


def test_idempotency_key_matches_go():
    assert idempotency_key("preflight", "1", "doc_1", "abc") == GO_PARITY_KEY


def test_backoff_bounds():
    rng = random.Random(1)
    for attempt in range(1, 40):
        d = delay_seconds(attempt, rng=rng)
        assert 0 <= d <= min(CAP_S, 5 * 2 ** (attempt - 1))
    with pytest.raises(ValueError):
        delay_seconds(0)


class FakeBlob:
    def __init__(self, objects):
        self.objects = objects

    def get(self, key, max_bytes):
        data = self.objects[key]
        if len(data) > max_bytes:
            raise ValueError("too big")
        return data


def make_job(**inp):
    inp.setdefault("mime", "application/pdf")
    inp = {k: v for k, v in inp.items() if v is not None}
    return Job(
        id="job_1",
        tenant_id="ten_1",
        document_id="doc_1",
        type="preflight",
        attempts=1,
        max_attempts=5,
        lease_seconds=300,
        input=inp,
        versions={},
        traceparent=None,
        started_at=None,
    )


def test_preflight_requires_mime():
    ctx = StageContext(blob=FakeBlob({"k": b"x"}))  # type: ignore[arg-type]
    with pytest.raises(StageError) as ei:
        PreflightStage().run(make_job(raw_key="k", sha256="0" * 64, mime=None), ctx)
    assert ei.value.code == "bad_input" and not ei.value.retryable


def test_preflight_checksum_mismatch_is_terminal():
    ctx = StageContext(blob=FakeBlob({"k": b"x"}))  # type: ignore[arg-type]
    with pytest.raises(StageError) as ei:
        PreflightStage().run(make_job(raw_key="k", sha256="0" * 64), ctx)
    assert ei.value.code == "checksum_mismatch" and not ei.value.retryable


def test_preflight_missing_object_is_retryable():
    ctx = StageContext(blob=FakeBlob({}))  # type: ignore[arg-type]
    with pytest.raises(StageError) as ei:
        PreflightStage().run(make_job(raw_key="missing", sha256="0" * 64), ctx)
    assert ei.value.retryable


def test_preflight_too_large_is_terminal():
    ctx = StageContext(blob=FakeBlob({"k": b"xx"}), max_object_bytes=1)  # type: ignore[arg-type]
    with pytest.raises(StageError) as ei:
        PreflightStage().run(make_job(raw_key="k", sha256="0" * 64), ctx)
    assert ei.value.doc_status == "failed_limits"


def test_unknown_parser_fails_at_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    from paperproof_worker.config import Config

    for k, v in {
        "PP_DATABASE_URL": "postgresql://x",
        "PP_S3_ENDPOINT_URL": "http://s3",
        "PP_S3_ACCESS_KEY": "a",
        "PP_S3_SECRET_KEY": "b",
        "PP_SCRATCH_DIR": "/scratch",
    }.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("PP_PARSER", "pymupdf-tesseract")
    cfg = Config.from_env()
    assert cfg.proc.parser == "pymupdf-tesseract" and cfg.proc.scratch_dir == "/scratch"
    monkeypatch.setenv("PP_PARSER", "Docling")
    with pytest.raises(RuntimeError, match="not a known parser"):
        Config.from_env()
    # A bad docling option fails at startup too, not as a per-job error on every document.
    monkeypatch.setenv("PP_PARSER", "docling")
    monkeypatch.setenv("PP_DOCLING_TABLE_MODE", "acurate")
    with pytest.raises(RuntimeError, match="PP_DOCLING_TABLE_MODE"):
        Config.from_env()
    monkeypatch.setenv("PP_DOCLING_TABLE_MODE", "accurate")
    assert Config.from_env().proc.parser == "docling"
