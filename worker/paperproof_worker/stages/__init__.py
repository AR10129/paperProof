"""Pipeline stages, keyed by job type."""

from paperproof_worker.stages.base import Stage
from paperproof_worker.stages.parse import ParseStage
from paperproof_worker.stages.preflight import PreflightStage

_STAGES: list[Stage] = [PreflightStage(), ParseStage()]
REGISTRY: dict[str, Stage] = {s.name: s for s in _STAGES}

__all__ = ["REGISTRY", "Stage"]
