"""Hides personal data before a text leaves for a language model, and puts it back in the answer.

Each value becomes a placeholder such as [PERSON_1]. The table that says which value it stands for
stays in memory for one document and is never stored (ADR-0013, as built). Detection runs on hostile
text, so callers run `redact` in the isolated child.

A value hidden by mistake is put back later, so it costs little. A value missed has left the building.
Company names, addresses, dates and amounts stay: they are what the model is asked for.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from functools import lru_cache
from typing import Any

from paperproof_worker.extract.types import Extraction

REDACTOR_VERSION = "presidio.v2"
KINDS = ("PERSON", "EMAIL", "PHONE", "CARD", "IBAN", "SSN", "ACCOUNT")

PROMPT_NOTE = (
    "\n- Personal data is replaced by placeholders in square brackets, such as [PERSON_1] or [PHONE_2]. "
    "Treat a placeholder as the printed value and copy it exactly, brackets included."
)

_PLACEHOLDER = re.compile(rf"\[?\b({'|'.join(KINDS)})_(\d{{1,5}})\b\]?")
_FROM_PRESIDIO = {"PERSON": "PERSON", "PHONE_NUMBER": "PHONE", "CREDIT_CARD": "CARD", "US_SSN": "SSN"}

_EMAIL = re.compile(r"[\w.+%'-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63}){1,5}")
_IBAN = re.compile(r"(?:\b|(?<=IBAN))[A-Z]{2}\d{2}(?:[ -]?[A-Z0-9]{4}){2,7}(?:[ -]?[A-Z0-9]{1,3})?\b")
# Scans glue label and number together: "ABA010673553".
_ACCOUNT = re.compile(
    r"\b(?:bank\s+)?(?:account|acct|a/c|routing|aba|sort\s+code|passport|driver'?s?\s+licen[cs]e)(?![a-z])\.?"
    r"\s{0,3}(?:(?:no|number|num|nr|code)\b\.?|#)?\s{0,3}[:#]?\s{0,3}"
    r"([A-Z]{0,4}\d[A-Z0-9]{0,30}(?:[ -][A-Z0-9]{0,11}\d[A-Z0-9]{0,11}){0,6})(?![A-Z0-9])",
    re.I,
)
_PHONE_LABEL = re.compile(r"(?:\b(?:tel|telephone|phone|ph|mobile|cell|fax|call)\b\.?|☎)[^\w(+]{0,4}$", re.I)
_PHONE_AFTER_LABEL = re.compile(
    r"\b(?:tel|telephone|phone|ph|mobile|cell|fax)\b\.?(?:\s*(?:no|number|#)\b\.?)?\s{0,3}[:#]?\s{0,3}"
    r"(\+?\(?\d[\d().\s/-]{5,20}\d(?:\s*(?:x|ext\.?)\s*\d{1,6})?)",
    re.I,
)
# Without a label: "+49 89 …", "(415) 555-0132", "415 555 0132" and a national number from its leading 0.
_PHONE_SHAPE = re.compile(
    r"(?<![\w.,-])(?:\+\d[\d().\s/-]{6,18}\d|\(\d{2,5}\)\s?\d[\d\s.-]{4,10}\d|0\d{2,5}[ /-]?\d{5,8}"
    r"|\d{3}([ .-])\d{3}\1\d{4})(?:\s?(?:x|ext\.?\s?)\d{1,6})?(?![\w,])"
)
# In a contact line the number beside an e-mail address is a phone number.
_PHONE_BY_EMAIL = re.compile(
    r"@[\w.-]{3,80}\s{1,3}(\d{9,12})(?!\w)|(?<!\w)(\d{9,12})\s(?:or\s)?[\w.+-]{1,64}@"
)
_UP, _WORD = "[^\\W\\d_a-zà-öø-ÿ]", "[^\\W\\d_]"  # letters of every alphabet, not only A to Z
_TOKEN = rf"(?:{_UP}(?:{_WORD}|['’-])+|{_UP}\.?)"
_NAME = (
    rf"{_TOKEN}(?:[ ](?:(?:van|von|de|der|den|del|della|di|da|la|le|el|bin|y|zu)[ ]){{0,2}}{_TOKEN}){{1,3}}"
)
_NAME_AFTER_LABEL = re.compile(
    r"(?i:\b(?:attn|attention|contact|name|by|c/o|dear|signed|signature|sales\s?person|cashier|server|insured"
    r"|claimant|patient|employee|(?:bill|sold|ship|deliver|invoice)(?:ed)?\s+to)\b\.?|/s/)"
    rf"\s{{0,3}}[:.]?\s{{0,3}}(?i:(?:mr|mrs|ms|dr)\.?\s+)?(?:/s/\s*)?({_NAME})"
)
_TITLED = re.compile(rf"\b(?:Mr|Mrs|Ms|Dr|Ing|Herr|Frau|Sra?)\.?\s+({_TOKEN}(?:\s{_TOKEN})?)")
_WORD_BEFORE = re.compile(rf"(?<![\w@.])({_UP}{_WORD}+) $")
_WORD_AFTER = re.compile(rf" ({_UP}{_WORD}+)(?![\w@])")
_COMPANY = re.compile(
    r"\b(?:inc|incorporated|llc|llp|ltd|limited|corp|corporation|co|company|plc|gmbh|ag|sa|bv|nv|lp|bank"
    r"|group|and sons|trust|university|department|services|solutions|gbr|kg|ohg|ug|sarl|srl)\b"
    r"|\b(?:e\.\s?v|s\.\s?l|s\.\s?a|s\.\s?r\.\s?l|s\.\s?coop)\b|&",
    re.I,
)
# A street named after a person. The model was trained on English and takes it for one.
_STREET = re.compile(
    r"\w{3,}(?:platz|stra(?:ß|ss)e|str\.|weg|allee|gasse|ring|damm|ufer)$"
    r"|^(?:calle|avenida|avda|plaza|paseo|ronda|rue|avenue|place|boulevard|via|piazza|viale|c/)\b"
    r"|\b(?:street|road|avenue|lane|drive|boulevard|court|square|way)$",
    re.I,
)
# What the name finder takes for a name on forms: "Bill to", "Ship Via", "Qty".
_NOT_NAMES = frozenset(
    """account address agreement amount attention attn authorized balance bill billing buyer by cash cashier
    change charge chief code company contact contract copy credit customer date day days dear deliver delivery
    department description director discount due effective email exhibit executive fax financial for from
    general grand gst hereby invoice item line mailto manager member mobile name net no note notes number of
    officer or order paid party payable payment per phone po president price product purchase qty quantity
    rate receipt ref remit sale sales seller server service ship shipping signature signed state sub subtotal
    tax tel telephone term terms thank thanks the title to total unit vat vendor vice via visa you your
    january february march april may june july august september october november december monday tuesday
    wednesday thursday friday saturday sunday
    rechnung rechnungsnummer rechnungsdatum rechnungsempfänger lieferant kunde datum betrag gesamtbetrag summe
    zwischensumme menge mwst an für von factura facturar a al cliente proveedor fecha importe cantidad precio
    facture facturer à client fournisseur montant quantité prix fattura fornitore data importo""".split()  # noqa: SIM905
)
_DATE_OR_AMOUNT = re.compile(
    r"^\W*(?:\d{1,2}[./-]\d{1,2}[./-]\d{2,4}|\d{4}[./-]\d{1,2}[./-]\d{1,2}|[$€£]?\s?\d{1,3}(?:[,.]\d{3})*[.,]\d{2})\W*$"
)


@dataclass(frozen=True)
class Span:
    start: int
    end: int
    kind: str
    score: float


@lru_cache(maxsize=1)
def _analyzer() -> Any:
    """Loads in seconds and stays in the child. Only recognizers that work offline are registered:
    the e-mail recognizer of Presidio downloads a list of domains."""
    from presidio_analyzer import AnalyzerEngine, RecognizerRegistry
    from presidio_analyzer.nlp_engine import NlpEngineProvider
    from presidio_analyzer.predefined_recognizers import (
        CreditCardRecognizer,
        PhoneRecognizer,
        SpacyRecognizer,
        UsSsnRecognizer,
    )

    nlp = NlpEngineProvider(
        nlp_configuration={
            "nlp_engine_name": "spacy",
            "models": [{"lang_code": "en", "model_name": "en_core_web_sm"}],
        }
    ).create_engine()
    registry = RecognizerRegistry(supported_languages=["en"])
    for r in (
        SpacyRecognizer(supported_entities=["PERSON"]),
        PhoneRecognizer(supported_regions=("US", "GB", "CA", "AU", "IN", "IE", "DE", "FR", "ES")),
        CreditCardRecognizer(),
        UsSsnRecognizer(),
    ):
        registry.add_recognizer(r)
    return AnalyzerEngine(registry=registry, nlp_engine=nlp, supported_languages=["en"])


def _trim_name(text: str, start: int, end: int) -> tuple[int, int] | None:
    """The part of a found name that can be a name, or None."""
    s = text[start:end]
    if cut := re.search(r"\s{2,}|[\n\t|:;,(]", s):
        s = s[: cut.start()]
    words = [(m.start(), m.end()) for m in re.finditer(r"\S+", s)]

    def bad(w: tuple[int, int]) -> bool:
        t = s[w[0] : w[1]].strip(".,'’\"").lower()
        return t in _NOT_NAMES or not any(c.isalpha() for c in t)

    while words and bad(words[0]):
        words.pop(0)
    while words and bad(words[-1]):
        words.pop()
    if not words:
        return None
    a, b = words[0][0], words[-1][1]
    name = s[a:b].rstrip(".,;:'’")
    if len(name) < 3 or any(c.isdigit() for c in name) or not name[0].isupper():
        return None
    if _COMPANY.search(name) or _STREET.search(name):
        return None
    a, b = start + a, start + a + len(name)
    if " " not in name:  # often only half of a name was found
        if (m := _WORD_BEFORE.search(text, max(0, a - 40), a)) and m[1].lower() not in _NOT_NAMES:
            a = m.start(1)
        elif (m := _WORD_AFTER.match(text, b)) and m[1].lower() not in _NOT_NAMES:
            b = m.end(1)
    return a, b


def _phone_ok(text: str, start: int, end: int) -> bool:
    """A bare run of digits is more often an invoice number, unless it is labelled as a phone number."""
    s = text[start:end]
    if _DATE_OR_AMOUNT.match(s):
        return False
    return bool(re.search(r"[(+]|\d[ .-]\d+[ .-]\d", s)) or bool(
        _PHONE_LABEL.search(text[max(0, start - 30) : start])
    )


def _spans(text: str, found: Iterable[Any]) -> list[Span]:
    out: list[Span] = []
    for r in found:
        kind = _FROM_PRESIDIO.get(r.entity_type)
        if kind == "PERSON":
            if t := _trim_name(text, r.start, r.end):
                out.append(Span(*t, kind, 0.6))
        elif kind == "PHONE":
            if _phone_ok(text, r.start, r.end):
                out.append(Span(r.start, r.end, kind, 0.7))
        elif kind and r.score >= 0.5:
            out.append(Span(r.start, r.end, kind, r.score))
    for pattern, kind, score in ((_EMAIL, "EMAIL", 1.0), (_IBAN, "IBAN", 0.95)):
        out += [Span(m.start(), m.end(), kind, score) for m in pattern.finditer(text)]
    for pattern, kind, score, group in (
        (_ACCOUNT, "ACCOUNT", 0.9, 1),
        (_PHONE_AFTER_LABEL, "PHONE", 0.8, 1),
        (_PHONE_BY_EMAIL, "PHONE", 0.8, None),
        (_PHONE_SHAPE, "PHONE", 0.75, 0),
    ):
        for m in pattern.finditer(text):
            n = m.lastindex or 0 if group is None else group
            if sum(c.isdigit() for c in m[n]) >= 5 and not _DATE_OR_AMOUNT.match(m[n]):
                out.append(Span(m.start(n), m.end(n), kind, score))
    for pattern in (_NAME_AFTER_LABEL, _TITLED):
        for m in pattern.finditer(text):
            if t := _trim_name(text, m.start(1), m.end(1)):
                out.append(Span(*t, "PERSON", 0.65))
    return _no_overlaps(out)


def _no_overlaps(spans: list[Span]) -> list[Span]:
    """The surest reading of a piece of text wins; of two equal ones the longer."""
    kept: list[Span] = []
    for s in sorted(spans, key=lambda s: (-s.score, s.start - s.end, s.start)):
        if all(s.end <= k.start or s.start >= k.end for k in kept):
            kept.append(s)
    return sorted(kept, key=lambda s: s.start)


def _recased(text: str) -> str:
    """The name finder learned from prose and does not see names IN CAPITALS. Same length."""
    words = re.sub(rf"{_UP}(?:{_UP}|['’-]){{2,}}", lambda m: m[0][0] + m[0][1:].lower(), text)
    return words if len(words) == len(text) else text


def find(texts: list[str]) -> list[list[Span]]:
    """Personal data in each text. A name found in one text is hidden in all of them."""
    engine = _analyzer()
    nlp = engine.nlp_engine
    wanted = list(_FROM_PRESIDIO)
    processed = {
        i: art for i, (_, art) in enumerate(nlp.process_batch([_recased(t) for t in texts], language="en"))
    }
    out = []
    for i, t in enumerate(texts):
        found = engine.analyze(t, "en", entities=wanted, nlp_artifacts=processed[i]) if t.strip() else []
        out.append(_spans(t, found))
    names = {
        texts[i][s.start : s.end]
        for i, spans in enumerate(out)
        for s in spans
        if s.kind == "PERSON" and " " in texts[i][s.start : s.end]
    }
    if names:
        again = re.compile(
            r"(?<!\w)(?:"
            + "|".join(
                r"\s+".join(map(re.escape, n.split())) for n in sorted(names, key=lambda n: (-len(n), n))
            )
            + r")(?!\w)",
            re.I,
        )
        out = [
            _no_overlaps(spans + [Span(m.start(), m.end(), "PERSON", 0.62) for m in again.finditer(texts[i])])
            for i, spans in enumerate(out)
        ]
    return out


@dataclass(frozen=True)
class Hidden:
    texts: list[str]
    values: dict[str, str]  # "PERSON_1" -> what is printed

    def restore(self, s: str) -> str:
        return _PLACEHOLDER.sub(lambda m: self.values.get(f"{m[1]}_{m[2]}", m[0]), s)


def hide(texts: list[str]) -> Hidden:
    # A document may contain "[PERSON_1]" itself. Ours are numbered after the highest one in it.
    taken = [int(m[2]) for t in texts for m in _PLACEHOLDER.finditer(t)]
    first = max(taken, default=0) + 1
    ids: dict[tuple[str, str], str] = {}
    next_no = dict.fromkeys(KINDS, first)
    out = []
    for text, spans in zip(texts, find(texts), strict=True):
        parts, at = [], 0
        for s in spans:
            key = (s.kind, text[s.start : s.end])
            if key not in ids:
                ids[key] = f"{s.kind}_{next_no[s.kind]}"
                next_no[s.kind] += 1
            parts += [text[at : s.start], f"[{ids[key]}]"]
            at = s.end
        out.append("".join([*parts, text[at:]]))
    return Hidden(out, {name: value for (_, value), name in ids.items()})


def redact_ir(ir: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    """A copy to build prompts from. It carries block texts only: table cells and word boxes
    repeat the same text and are left out, so they cannot leak it."""
    hidden = hide([b["text"] for b in ir["blocks"]])
    keep = ("block_id", "page_no", "reading_order", "type", "section_path", "boilerplate", "bbox", "level")
    blocks = [
        {**{k: b[k] for k in keep if k in b}, "text": t}
        for b, t in zip(ir["blocks"], hidden.texts, strict=True)
    ]
    # A section path repeats headings.
    paths = [p for b in blocks for p in b.get("section_path", [])]
    back = {v: f"[{k}]" for k, v in hidden.values.items()}
    if paths and back:
        find_back = re.compile("|".join(map(re.escape, sorted(back, key=len, reverse=True))))
        for b in blocks:
            b["section_path"] = [find_back.sub(lambda m: back[m[0]], p) for p in b.get("section_path", [])]
    pages = [{k: p[k] for k in ("page_no", "page_kind", "blank") if k in p} for p in ir["pages"]]
    return {"pages": pages, "blocks": blocks, "tables": []}, hidden.values


def restore_extraction(ext: Extraction, values: dict[str, str]) -> Extraction:
    hidden = Hidden([], values)

    def walk(v: Any) -> Any:
        if isinstance(v, str):
            return hidden.restore(v)
        if isinstance(v, list):
            return [walk(x) for x in v]
        if isinstance(v, dict):
            return {k: walk(x) for k, x in v.items()}
        return v

    fields = {
        k: replace(
            c,
            value=walk(c.value),
            evidence=tuple(replace(e, quote=hidden.restore(e.quote)) for e in c.evidence),
        )
        for k, c in ext.fields.items()
    }
    return replace(ext, fields=fields, line_items=walk(ext.line_items), structure=walk(ext.structure))
