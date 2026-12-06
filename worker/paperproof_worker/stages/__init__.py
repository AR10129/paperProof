"""Pipeline stages, keyed by job type."""

from paperproof_worker.stages.base import Stage
from paperproof_worker.stages.preflight import PreflightStage

REGISTRY: dict[str, Stage] = {s.name: s for s in [PreflightStage()]}

__all__ = ["REGISTRY", "Stage"]
