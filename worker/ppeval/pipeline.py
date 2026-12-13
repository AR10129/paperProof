"""The worker's extract + validate steps as one extractor, so evals score what is stored."""

from __future__ import annotations

from typing import Any

from paperproof_worker.extract.rules import RulesExtractor
from paperproof_worker.extract.types import Candidate, Extraction
from paperproof_worker.validate import RULE_VERSION, validate


class ValidatedRules:
    name = "pipeline"

    def __init__(self) -> None:
        self.inner = RulesExtractor()

    def versions(self) -> dict[str, str]:
        return {**self.inner.versions(), "extractor": self.name, "validate": RULE_VERSION}

    def extract(self, ir: dict[str, Any], doc_type: str) -> Extraction:
        ext = self.inner.extract(ir, doc_type)
        v = validate(ext, ir)
        fields: dict[str, Candidate] = {}
        for name, c in ext.fields.items():
            f = v.fields[name]
            value = f.value["amount"] if isinstance(f.value, dict) else f.value
            if name == "currency" and value is None and c.value is not None:
                fields[name] = Candidate(None, "not_found")  # "$" is not an answer, and not shown as one
                continue
            if name == "renewal_notice_days" and isinstance(value, int):
                value = f"{value} days"
            # A value that cannot be normalized stays as printed: it is wrong, not missing.
            fields[name] = Candidate(value if value is not None else c.value, f.status, c.evidence)
        flags = [{"code": x.code, "fields": list(x.fields), "message": x.message} for x in v.flags]
        return Extraction(ext.doc_type, fields, ext.line_items, {**ext.info, "flags": flags, "cost_usd": 0.0})
