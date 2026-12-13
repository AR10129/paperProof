"""Pipeline stages, keyed by job type."""

from paperproof_worker.stages.base import Stage
from paperproof_worker.stages.parse import ParseStage
from paperproof_worker.stages.preflight import PreflightStage
from paperproof_worker.stages.understand import ClassifyStage, ExtractStage, ValidateStage

_STAGES: list[Stage] = [PreflightStage(), ParseStage(), ClassifyStage(), ExtractStage(), ValidateStage()]
REGISTRY: dict[str, Stage] = {s.name: s for s in _STAGES}

__all__ = ["REGISTRY", "Stage"]
