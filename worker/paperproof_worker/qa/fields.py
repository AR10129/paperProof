"""Which extracted field a question is about, if any.

The pipeline has read "total" or "governing law" already, with evidence, and a person may have
corrected it. That beats reading the passages again.

A linear classifier on the embedding of the question. Its classes are the fields, and topics that
no field holds (their names start with "-"), so that a question about a penalty is not taken by the
nearest field. `ppeval ask-fields --train` fits it on evals/qa/ways_to_ask.txt.
"""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path

import numpy as np

from paperproof_worker.qa.models import Floats

FIELDS_VERSION = "fields.v2"
WEIGHTS = Path(__file__).with_name(f"{FIELDS_VERSION}.json")
# Below it the passages are read instead. Chosen on styles of asking that the classifier had not seen.
MIN_PROBABILITY = 0.5
# There is no field for the date of signing. Most contracts take effect on that day, and the quote shows it.
_SAME_AS = {"signing_date": "effective_date"}
# A contract gives its end as a date or as a duration. If one was not found, the other answers the question.
INSTEAD = {"term": "expiration_date", "expiration_date": "term"}


@cache
def _weights() -> dict[str, tuple[list[str], Floats]]:
    d = json.loads(WEIGHTS.read_text(encoding="utf-8"))
    return {t: (m["topics"], np.array(m["weights"], dtype=np.float32)) for t, m in d["types"].items()}


def topic_for(doc_type: str, question: Floats) -> tuple[str, float]:
    """The most likely topic and its probability."""
    topics, w = _weights()[doc_type]
    z = np.append(question, np.float32(1)) @ w
    p = np.exp(z - z.max())
    best = int(p.argmax())
    return topics[best], float(p[best] / p.sum())


def field_for(doc_type: str, question: Floats) -> str | None:
    """`question` is the embedding of the question. None: no field answers it."""
    if doc_type not in _weights():
        return None
    topic, p = topic_for(doc_type, question)
    if topic.startswith("-") or p < MIN_PROBABILITY:
        return None
    return _SAME_AS.get(topic, topic)
