"""Typed stage errors. Every failure is recorded as {code, message, retryable}."""

from __future__ import annotations


class StageError(Exception):
    def __init__(self, code: str, message: str, *, retryable: bool, doc_status: str | None = None):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.retryable = retryable
        # Terminal document status to set when this error is final (e.g. failed_encrypted).
        self.doc_status = doc_status

    def as_json(self) -> dict[str, object]:
        return {"code": self.code, "message": self.message, "retryable": self.retryable}


class LostLease(Exception):
    """The job was reaped and possibly reclaimed by another worker; drop our result."""
