"""Page classification and document splitting (PIPELINE_CONTRACTS §4, ADR-0022)."""

from paperproof_worker.classify.model import CLASSIFIER_VERSION, LABELS, PageLabel, classify_text
from paperproof_worker.classify.segment import Segment, classify_document

__all__ = ["CLASSIFIER_VERSION", "LABELS", "PageLabel", "Segment", "classify_document", "classify_text"]
