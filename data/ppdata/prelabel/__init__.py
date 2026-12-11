"""Holdout pre-labeling (ADR-0007, ADR-0020)."""

from __future__ import annotations

from ppdata.prelabel.base import Labeler


def get_labeler(name: str, model: str | None = None) -> Labeler:
    if name == "gemini":
        from ppdata.prelabel.gemini import GeminiLabeler

        return GeminiLabeler(model=model)
    if name == "fake":
        from ppdata.prelabel.fake import FakeLabeler

        return FakeLabeler()
    raise ValueError(f"unknown labeler {name!r} (gemini | fake)")
