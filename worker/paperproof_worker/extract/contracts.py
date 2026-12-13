"""Contracts: read every part of the file on its own (map), then decide which text counts (reduce).

map:    read_part(part) -> candidates of the agreement, of one exhibit, or of one amendment
reduce: merge(parts)    -> one candidate per field, with where it came from and what it replaced
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, replace
from itertools import pairwise
from typing import Any

from paperproof_worker.extract import clauses
from paperproof_worker.extract.clauses import Hit, Sentence
from paperproof_worker.extract.structure import AMENDMENT, BODY, EXHIBIT, Part, section_map, split_parts
from paperproof_worker.extract.types import Candidate, Evidence, Extraction, field_names
from paperproof_worker.normalize import DAYS_PER, NUMBER_WORDS, parse_date, parse_duration

VERSION = "contracts.v1"
CLAUSE_FIELDS = frozenset(clauses.CLAUSES) - {"renewal_notice_days"} | {"auto_renewal"}
# An amendment has its own title and date, and names the same parties. They do not replace the agreement's.
NOT_AMENDED = frozenset({"title", "parties", "effective_date"})
# Values short enough to compare between parts. Two clause sentences always differ in wording.
COMPARED = frozenset({"governing_law", "expiration_date", "term", "renewal_notice_days"})
PREAMBLE_CHARS = 4000
MIN_TERM_SCORE = 3
MAX_NOTICE_DAYS = 365

_STATES = (
    "Alabama|Alaska|Arizona|Arkansas|California|Colorado|Connecticut|Delaware|Florida|Georgia|Hawaii|Idaho|"
    "Illinois|Indiana|Iowa|Kansas|Kentucky|Louisiana|Maine|Maryland|Massachusetts|Michigan|Minnesota|"
    "Mississippi|Missouri|Montana|Nebraska|Nevada|New Hampshire|New Jersey|New Mexico|New York|"
    "North Carolina|North Dakota|Ohio|Oklahoma|Oregon|Pennsylvania|Rhode Island|South Carolina|"
    "South Dakota|Tennessee|Texas|Utah|Vermont|West Virginia|Virginia|Washington|Wisconsin|Wyoming|"
    "District of Columbia|Puerto Rico"
)
_COUNTRIES = (
    "People's Republic of China|PRC|China|Hong Kong|Taiwan|England and Wales|England|Scotland|Wales|"
    "Northern Ireland|Ireland|United Kingdom|Federal Republic of Germany|Germany|France|Switzerland|Austria|"
    "Belgium|Netherlands|Luxembourg|Italy|Spain|Portugal|Sweden|Norway|Denmark|Finland|Poland|Czech Republic|"
    "Hungary|Greece|Cyprus|Malta|Russian Federation|Russia|Ukraine|Turkey|Israel|Japan|South Korea|Korea|"
    "India|Pakistan|Singapore|Malaysia|Indonesia|Thailand|Vietnam|Philippines|New South Wales|Victoria|"
    "Queensland|Australia|New Zealand|Ontario|Quebec|British Columbia|Alberta|Manitoba|Saskatchewan|"
    "Nova Scotia|New Brunswick|Canada|Mexico|Brazil|Argentina|Chile|Colombia|Peru|South Africa|Nigeria|"
    "Kenya|Egypt|United Arab Emirates|Dubai|Saudi Arabia|Cayman Islands|British Virgin Islands|Bermuda|"
    "Bahamas|Jersey|Guernsey"
)
_MONTH = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sept?(?:ember)?"
    r"|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?"
)
DATE = (
    rf"(?:\d{{1,2}}\s?(?:st|nd|rd|th)?\s+(?:day\s+of\s+)?{_MONTH},?\s+(?:of\s+)?\d{{4}}"
    rf"|{_MONTH}\s+\d{{1,2}}\s?(?:st|nd|rd|th)?\s?,?\s+\d{{4}}|\d{{1,2}}/\d{{1,2}}/\d{{2,4}})"
)
_N = rf"(?:\d+|(?:{'|'.join(NUMBER_WORDS)})(?:[- ](?:one|two|three|four|five|six|seven|eight|nine))?)"
DURATION = (
    rf"{_N}\b\s*(?:\(\s*\d+\s*\)\s*)?-?\s*(?:calendar |business |full |consecutive )?(?:day|month|year)s?"
)


@dataclass(frozen=True)
class Text:
    """Sentences joined into one string that still knows which block every character is from."""

    text: str
    pieces: tuple[tuple[int, str, str], ...]  # (start, block_id, text)

    @classmethod
    def of(cls, sents: list[Sentence]) -> Text:
        pieces, pos = [], 0
        for s in sents:
            for block_id, t in s.pieces:
                pieces.append((pos, block_id, t))
                pos += len(t) + 1
        return cls(" ".join(t for _, _, t in pieces), tuple(pieces))

    def cite(self, start: int, end: int) -> tuple[Evidence, ...]:
        out = []
        for pos, block_id, t in self.pieces:
            lo, hi = max(start, pos), min(end, pos + len(t))
            if lo < hi and (quote := t[lo - pos : hi - pos].strip()):
                out.append(Evidence(block_id, quote))
        return tuple(out)

    def find(self, pattern: str, value: str, flags: int = 0) -> Candidate | None:
        m = re.search(pattern, self.text, flags)
        return Candidate(m[value], "found", self.cite(m.start(), m.end())) if m else None


# ---------------------------------------------------------------- map


def read_part(part: Part) -> dict[str, Candidate]:
    sents = clauses.sentences(part.blocks)
    # A price list is not a clause, however often it says "percentage".
    tables = {b["block_id"] for b in part.blocks if b["type"] == "table"}
    hits = clauses.find_clauses([s for s in sents if not all(i in tables for i, _ in s.pieces)])
    whole = Text.of(sents)
    found: dict[str, Candidate | None] = {
        "title": _title(part),
        "parties": _parties(whole),
        "governing_law": _governing_law(whole, hits.get("governing_law", [])),
        "effective_date": _effective_date(whole, hits.get("effective_date", [])),
        "expiration_date": _expiration_date(hits.get("expiration_date", []), sents),
        "term": _term(hits.get("expiration_date", []), sents),
        "renewal_notice_days": _renewal_notice(
            hits.get("renewal_notice_days", []), hits.get("renewal_term", [])
        ),
    }
    for name in clauses.CLAUSES:
        if name in CLAUSE_FIELDS and (h := hits.get(name)):
            found[name] = _clause(h)
    if h := [x for x in hits.get("renewal_term", []) if _RENEWS_ITSELF.search(x.sentence.text)]:
        found["auto_renewal"] = _clause(h)
    return {k: c for k, c in found.items() if c is not None}


def _clause(hits: list[Hit]) -> Candidate:
    """The most likely sentence is the value; the others above the threshold are shown as evidence too."""
    ev = [Evidence(block_id, t) for h in hits for block_id, t in h.sentence.pieces]
    return Candidate(hits[0].sentence.text, "found", tuple(dict.fromkeys(ev)))


_RENEWS_ITSELF = re.compile(
    r"\bautomatic(?:ally)?\b|\bself[- ]renew"
    r"|\b(?:shall|will|is|be)\b[^.;]{0,60}\b(?:renew|extend)\w*[^.;]{0,300}"
    r"\bunless\b|\bunless\b[^.;]{0,300}\b(?:shall|will)\b[^.;]{0,40}\b(?:renew|extend)"
    r"|\b(?:year[- ]to[- ]year|month[- ]to[- ]month|evergreen)\b",
    re.I,
)

_TITLE_WORD = re.compile(
    r"\b(?:agreement|contract|amendment|lease|licen[sc]e|addendum|undertaking|letter of intent|memorandum"
    r"|terms and conditions|covenant)\b",
    re.I,
)


_FILING_LABEL = re.compile(r"^(?:EX(?:HIBIT)?[-. ]*\(?\d[\w.()-]*\s*)+(?:[-:]\s*)?", re.I)
_TITLE_TAIL = re.compile(
    rf"\W*(?:\bPage \d+.*|\b(?:dated?|effective|made|entered)\b.*|\b(?:by and )?between\b.*|{DATE}.*)$", re.I
)
_THIS_AGREEMENT = re.compile(
    r"\b(?:This|THIS)\s+(?P<t>(?:[A-Z][\w/&'-]*,? |and |of |for |to |the |in ){0,12}"
    r"(?:Agreement|AGREEMENT|Contract|CONTRACT|Amendment|AMENDMENT|Addendum|ADDENDUM|Lease|LEASE))\b"
)


def _title(part: Part) -> Candidate | None:
    if part.kind == AMENDMENT and part.title:
        b = next((b for b in part.blocks if _one_line(b["text"]) == part.title), None)
        if b:
            return Candidate(part.title, "found", (Evidence(b["block_id"], part.title),))
    for b in part.blocks[:12]:
        t = _FILING_LABEL.sub("", _one_line(b["text"]))  # "EXHIBIT 10.2 DISTRIBUTOR AGREEMENT"
        if len(t) > 400 or re.search(r"\bshall\b|\b(?:is|are) (?:made|entered)", t):
            continue
        if m := _COMPANY.match(t):  # the company's name printed above the title
            rest = t[m.end() :].strip(" ,-")
            t = rest if _TITLE_WORD.search(rest) else t
        t = _TITLE_TAIL.sub("", t).strip(" ,;:-")
        if _TITLE_WORD.search(t) and len(t) <= 130 and re.match(r"\W*[A-Z]", t):
            return Candidate(t, "found", (Evidence(b["block_id"], t),))
    # No heading: the first sentence says what the document calls itself.
    for b in part.blocks[:30]:
        t = _one_line(b["text"])
        if (m := _THIS_AGREEMENT.search(t)) and m["t"].lower() not in ("agreement", "contract", "amendment"):
            return Candidate(m["t"], "found", (Evidence(b["block_id"], m["t"]),))
    return None


def _one_line(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


_PLACE = rf"(?P<p>{_STATES}|{_COUNTRIES})"
_LAWS_OF = re.compile(
    rf"\blaws?\b(?:,? (?:and|or) [\w ]{{1,30}}?)? ?(?:of|in"
    rf"|applicable in) ?(?:the )?(?:[\w,' -]{{0,40}}? of )?(?:the )?"
    rf"{_PLACE}\b|\b(?P<q>{_STATES}|{_COUNTRIES}) (?:\w+ )?laws?\b",
    re.I,
)
_US_LAW = re.compile(r"\blaws? of the (?P<p>United States(?: of America)?)\b", re.I)
_GOVERNS = re.compile(r"\bgovern|\bconstru|\binterpret|\bin accordance with|\bapplicable law", re.I)


def _governing_law(whole: Text, hits: list[Hit]) -> Candidate | None:
    """The clause that says so; other mentions ("patent laws of ...") do not count."""
    for t in [*(Text.of([h.sentence]) for h in hits), whole]:
        for pattern in (_LAWS_OF, _US_LAW):
            for m in pattern.finditer(t.text):
                near = t.text[max(0, m.start() - 200) : m.end() + 60]
                if _GOVERNS.search(near):
                    return Candidate(m["p"] or m.groupdict().get("q"), "found", t.cite(m.start(), m.end()))
    return None


_MADE = (
    r"(?:effective(?: date)?(?: is| as of|:| on)?|dated(?: as of| effective as of)?|as of|made (?:this|on)"
    r"|entered into(?: as of| on| this)?|commenc\w+ on|executed (?:on|as of|this))"
)


def _effective_date(whole: Text, hits: list[Hit]) -> Candidate | None:
    head = whole.text[:PREAMBLE_CHARS]
    near = rf"{_MADE}(?:,? the)?(?: this)?\W{{0,3}}(?P<d>{DATE})"
    stated = [
        rf"(?P<d>{DATE})\W{{0,4}}\(?(?:the )?\W{{0,3}}(?:\w+ )?Effective Date",
        # not "commence on the Effective Date and continue until January 1, 2018"
        rf"effective date(?:(?!until|through|expir|terminat|\bend)[^.;]){{0,60}}?(?P<d>{DATE})",
        rf"effective (?:as of |on |from )?(?:the )?(?P<d>{DATE})",
    ]
    for pattern in (*stated, near):
        if m := re.search(pattern, head, re.I):
            return Candidate(m["d"], "found", whole.cite(m.start("d"), m.end("d")))
    for h in hits:
        t = Text.of([h.sentence])
        if c := t.find(rf"(?P<d>{DATE})", "d", re.I):
            return c
    written = DATE.rsplit("|", 1)[0] + ")"  # a letter has its date on top; 3/20/2020 is a print stamp
    if m := re.search(rf"(?P<d>{written})", head[:1200], re.I):
        return Candidate(m["d"], "found", whole.cite(m.start("d"), m.end("d")))
    return whole.find(near, "d", re.I) or whole.find(rf"\bdated?\b\W{{0,6}}(?P<d>{DATE})", "d", re.I)


_ENDS = (
    r"(?:expir\w+|terminat\w+|until|through|ending|ends?|to and including)"
    r"(?:[^.;]{0,40}?\b(?:on|is|as of|at|of|until|through))?"
)


_ITSELF = re.compile(
    r"\bthis (?:\w+ )?agreement\b|\bthe agreement\b|\b(?:initial )?term\b"
    r"|\bobligations? (?:\w+ ){0,4}(?:hereunder|under this)"
    r"|\bhereunder\b|\bset forth herein\b",
    re.I,
)


def _expiration_date(hits: list[Hit], sents: list[Sentence]) -> Candidate | None:
    texts = [h.sentence for h in hits]
    texts += [s for s in sents if _ITSELF.search(s.text) and re.search(r"\bterm\b", s.text, re.I)]
    for s in texts:
        if c := Text.of([s]).find(rf"\b{_ENDS}\W{{0,3}}(?:the )?(?P<d>{DATE})", "d", re.I):
            return c
    return None


_LASTS = re.compile(
    r"\bterminat\w*|\bexpir\w*|\b(?:remains?|continues?|be|is) (?:\w+ ){0,3}(?:effect|force|effective)\b"
    r"|\bcontinu\w+"
    r"|\bceas\w+|\bterm\b|\bsurviv\w+|\bin effect\b|\bbinding\b",
    re.I,
)
_COUNTED_FROM = re.compile(
    r"\W{0,3}(?:from|after|following|of|beginning|commencing|starting)\b[^.;]{0,40}?"
    r"\b(?:date|hereof|effective|execution|signing|commencement)\b",
    re.I,
)
_OTHER_PERIOD = re.compile(
    r"\bemploy(?:ment|ed)|\bthereafter\b|\bsolicit|\bcompet|\bnotice\b|\bwritten\b|\bpreceding\b|\bcure\b",
    re.I,
)


# "It remains in force", "The obligations shall terminate": the sentence does not name the agreement.
_ITSELF_IMPLIED = re.compile(
    r"^\W*(?:It|(?:The|All|These) (?:\w+ ){0,2}obligations?)\b(?=[^.;]{0,60}?"
    r"\b(?:in (?:full )?(?:force|effect)|terminat|expir|surviv|continu))",
    re.I,
)
_ABOUT_AGREEMENT = re.compile(r"\bagreement\b|\bterm\b", re.I)


def _term(hits: list[Hit], sents: list[Sentence]) -> Candidate | None:
    """How long the agreement itself lasts, not a non-compete or a notice period."""
    likely = {h.sentence for h in hits}
    best: tuple[int, Candidate] | None = None
    for s in sents:
        implied = _ITSELF_IMPLIED.match(s.text) is not None
        if not ((implied or _ITSELF.search(s.text)) and _LASTS.search(s.text)):
            continue
        t = Text.of([s])
        for m in re.finditer(DURATION, t.text, re.I):
            d = parse_duration(m[0])
            before, after = t.text[max(0, m.start() - 160) : m.start()], t.text[m.end() :][:80]
            if d is None or not (verb := _LASTS.search(before)) or not (implied or _ITSELF.search(before)):
                continue
            score = 1 + (s in likely) + (_COUNTED_FROM.match(after) is not None)
            score += implied or _ABOUT_AGREEMENT.search(before[: verb.end()]) is not None
            score += implied and re.search(r"\bin (?:full )?(?:force|effect)\b", before, re.I) is not None
            score += re.match(r"\W*(?:[\w.()]+ )?(?:initial )?term\b", s.text, re.I) is not None
            score -= 2 * (_OTHER_PERIOD.search(before[-60:] + " " + after[:40]) is not None)
            score -= d[1] == "day"
            if score >= MIN_TERM_SCORE and (best is None or score > best[0]):
                value = f"{d[0]} {d[1]}{'' if d[0] == 1 else 's'}"
                best = (score, Candidate(value, "found", t.cite(m.start(), m.end())))
    return best[1] if best else None


_STOPS_RENEWAL = re.compile(
    r"\bunless\b|\bterminat|\bcancel|\bnon-?renew|\bnot (?:to |wish |intend |be )*(?:renew|extend)"
    r"|\bnot\b[^.;]{0,40}renew",
    re.I,
)


_OPTION = re.compile(
    r"\b(?:option|right|elect\w*|wish\w*|desire\w*|request\w*|intent\w*) (?:\w+ ){0,3}to (?:renew|extend)",
    re.I,
)


def _renewal_notice(notice: list[Hit], renewal: list[Hit]) -> Candidate | None:
    """Notice that stops a renewal. Notice to use an option to renew is the opposite."""
    hits = [h for h in notice if not _OPTION.search(h.sentence.text)]
    hits += [h for h in renewal if _STOPS_RENEWAL.search(h.sentence.text)]
    for h in hits:
        t = Text.of([h.sentence])
        best = None
        for m in re.finditer(DURATION, t.text, re.I):
            before, after = t.text[max(0, m.start() - 120) : m.start()], t.text[m.end() : m.end() + 120]
            days = parse_duration(m[0])
            if days is None or days[0] * DAYS_PER[days[1]] > MAX_NOTICE_DAYS:
                continue
            if not re.search(r"\bnotic|\bnotif|\badvis", before + after, re.I):
                continue
            # "at least sixty (60) days prior to the end", not "renewed for one (1) year unless notice"
            score = 2 * bool(re.match(r"\W{0,3}(?:\w+ ){0,3}(?:prior|before|advance|notice)", after, re.I))
            score += bool(re.search(r"(?:at least|less than|than|within|minimum of)\W{0,2}$", before, re.I))
            if score and (best is None or score > best[0]):
                best = (score, m)
        if best:
            return Candidate(best[1][0], "found", t.cite(best[1].start(), best[1].end()))
    return None


_FORMS = (
    r"Inc|Incorporated|LLC|L\.L\.C|LLP|L\.L\.P|LP|L\.P|Corp|Corporation|Company|Co|Ltd|Limited|PLC|"
    r"GmbH|AG|S\.A|SA|S/A|N\.V|NV|B\.V|BV|A/S|AB|Trust|Bank|Fund|Partners|Partnership|Association|"
    r"University|Group|Holdings|N\.A|Pty|Foundation|Institute|LTDA|S\.R\.L|K\.K"
)
# "a Delaware corporation" describes a party; "Acme Corporation" and "ACME CORPORATION" name one.
_SUFFIX = f"(?:{_FORMS}|{_FORMS.upper()})"
_HAS_SUFFIX = re.compile(rf"\b{_SUFFIX}\b")
_NAME_WORD = r"(?:[A-Z0-9][\w.'&/\u2019-]*|&|of|and|the|for|de)"
_COMPANY = re.compile(
    rf"(?<![\w.])[A-Z0-9][\w.'&/\u2019-]*(?:,? {_NAME_WORD}){{0,9}}?,? {_SUFFIX}\b\.?(?:,? {_SUFFIX}\b\.?)*"
)
_OPENING = re.compile(
    r"\b(?:(?:by and )?(?:between|among)(?: and among)?|PARTIES ?:|Parties ?:)\W{0,3}\s*", re.I
)
_PREAMBLE_END = re.compile(
    r"\b(?:WHEREAS|RECITALS?|W ?I ?T ?N ?E ?S ?S ?E ?T ?H|BACKGROUND|(?:NOW,? )?THEREFORE"
    r"|In consideration|agree as follows"
    r"|TABLE OF CONTENTS)\b",
    re.I,
)
_NAME_END = re.compile(
    r",? (?:an?|with|having|whose|located|and its|and their|on behalf|organized|individually"
    r"|including|residing|through"
    r"|acting|doing|d/b/a|dba|c/o|as|is|are|dated|at|in its|on|who|which|hereinafter|together"
    r"|collectively|divisions"
    r"|effective|duly|incorporated (?:in|under))\b|\(|;|:"
    r"|(?<!\b[A-Z])(?<!\bSt)(?<!\bDr)(?<!\bMr)\.\s+[A-Z][a-z]",
)
_ADDRESS = re.compile(
    r"\b(?:street|avenue|ave|road|rd|suite|floor|boulevard|blvd|drive|lane|p\.?o\.? box|city|usa)\b\.?", re.I
)
_PERSON = re.compile(
    r"(?:(?:Dr|Mr|Mrs|Ms)\. )?[A-Z][\w'\u2019-]+\.?(?: [A-Z][\w'\u2019-]*\.?){1,3}(?:,? (?:Jr|Sr)\.?)?"
)
_ROLE = (
    r"(?:company|employee|part(?:y|ies)|undersigned|recipient|discloser|executive|you|us|me"
    r"|agreement|parent|buyer"
    r"|seller|customer|supplier|licens[oe][re]|contractor|distributor|manufacturer|developer|client|reseller"
    r"|franchisee|franchisor|agent|consultant|director|carrier|address|purpose|affiliates?|and"
    r"|evaluation material"
    r"|confidential information)"
)
_NOT_NAME = re.compile(
    rf"(?:the )?(?:master |independent |affiliated )?{_ROLE}(?:(?: and| or|'s|\u2019s|,| named)\b.*)?",
    re.I,
)
_SENTENCE_WORD = re.compile(
    r"(?:It|This|These|Each|All|Any|Such|If|Once|Whereas|WHEREAS|Exhibit|EXHIBIT|Section|Article|I|My"
    r"|We|Our|No|In"
    r"|Certain|Designated|Either|Both|Neither|Upon|During|For|FOR)\b"
)
_SENTENCE_END = re.compile(
    r"(?<!\bInc)(?<!\bLtd)(?<!\bLLC)(?<!\bCorp)(?<!\bCo)(?<!\b[A-Z])\.[\"\u201d]?\s+(?=[A-Z])"
)
# Between two names. "Boston Safe Deposit and Trust Company" is one: what follows is only a legal form.
_NEXT_NAME = re.compile(
    rf"(?:[,;]?\s+(?:and|AND|And)|;)\s+"
    rf"(?!(?:(?:Trust|Savings|Loan|Sons|Company) )?{_SUFFIX}\b)(?=[A-Z(\u201c\"])"
)


_SMALL_WORDS = frozenset({"of", "and", "the", "for", "in", "de", "la", "du", "van", "von", "und", "on"})


def _clean_party(s: str) -> str | None:
    quotes = " ,\"\u201c\u201d\u2018\u2019'"
    s = re.sub(r"^\W*(?:(?:and|by|between|among|\(?[0-9a-z]{1,2}[).])\s+)*", "", s, flags=re.I)
    s = re.sub(r"^the\s+", "", s)  # "the Acme Trust"; "The Acme Company" is printed as part of the name
    if m := _NAME_END.search(s):
        s = s[: m.start()]
    # "Acme, Inc. and" / "Acme Bank, not": the name ends with its legal form.
    forms = list(re.finditer(rf"\b{_SUFFIX}\b\.?(?: of (?!Delaware)[A-Z][a-z]+| Americas?\b)?", s))
    if forms and forms[-1].start() > 0:
        s = s[: forms[-1].end()]
    s = re.sub(r",? (?:M\.?D\.?|Ph\.?D\.?|Esq\.?)$", "", s.strip(quotes)).strip(quotes)
    if not re.search(r"\b(?:inc|ltd|co|corp|l\.p|n\.a|s\.a|l\.l\.c|n\.v|b\.v|jr|sr|g\.i\.e)\.$", s, re.I):
        s = s.rstrip(".")  # the sentence's full stop
    if not forms and (_ADDRESS.search(s) or re.match(r"\d", s)):
        return None
    if _NOT_NAME.fullmatch(s) or _SENTENCE_WORD.match(s) or re.fullmatch(rf"{_SUFFIX}\.?", s):
        return None  # a defined term, a sentence or half a name
    if len([w for w in re.findall(r"(?<![\w'’-])[a-z]{2,}\b", s) if w not in _SMALL_WORDS]) > 1:
        return None  # "Capacity Types shall be categorized"
    return s if 3 <= len(s) <= 90 and re.match(r"[a-z]{0,4}[A-Z0-9]", s) else None


def _introduced(body: str) -> list[tuple[str, int, int]]:
    """Names in "A, a Delaware corporation ("X"), and B, an individual ("Y")"."""
    found: list[tuple[str, int, int]] = []
    pos = 0
    for chunk in re.split(r"(\([^()]{0,200}\))", body):
        if not chunk.startswith("("):
            named = body[pos + len(chunk) : pos + len(chunk) + 1] == "("
            cuts = [0, *(m.end() for m in _NEXT_NAME.finditer(chunk)), len(chunk)]
            for start, end in pairwise(cuts):
                name = _clean_party(chunk[start:end])
                if not name or any(_same(name, f[0]) for f in found):
                    continue
                last = end == len(chunk)
                if not (
                    _HAS_SUFFIX.search(name)
                    or (last and named)
                    or (_PERSON.fullmatch(name) and len(found) < 2)
                ):
                    continue
                at = body.find(name, pos + start)
                if at >= 0:
                    found.append((name, at, at + len(name)))
        pos += len(chunk)
    return found


_SIGNED_BY = re.compile(rf"(?P<n>{_COMPANY.pattern})\W{{0,12}}(?:By|BY)\b\s*:")
# "Sincerely, / Managing Director ACME, INC. By:" — the line before the company's name.
_BEFORE_SIGNATURE = re.compile(
    rf"^(?:.*\b(?:Director|Officer|President|Chairman|Counsel|Secretary|Treasurer|Manager|Sincerely"
    rf"|AGREED|Agreed"
    rf"|ACCEPTED|EMPLOYEE|Title|Date|CEO|CFO)\b\W*|{DATE}\W*)(?=[A-Z])"
)


# "Party A (Shipper): ZTO Express Co., Ltd. Address: ... Party B: ..."
_LETTERED = re.compile(
    r"\bParty [A-D]\W{0,3}(?:\([^()]{1,60}\)\s*)?[:\uff1a]\s*(?P<n>[^:\uff1a]{3,120}?)"
    r"(?=\s*(?:\(|\bParty [A-D]\b|\b[A-Z][\w ]{2,30}[:\uff1a]|$))"
)


def _parties(whole: Text) -> Candidate | None:
    head = whole.text[: 3 * PREAMBLE_CHARS]
    best: list[tuple[str, int, int]] = []
    for m in _LETTERED.finditer(head):
        if (name := _clean_party(m["n"])) and all(not _same(name, f[0]) for f in best):
            at = head.find(name, m.start("n"))
            best.append((name, at, at + len(name)))
    for m in list(_OPENING.finditer(head))[:8]:
        body = head[m.end() : m.end() + 1500]
        if e := _PREAMBLE_END.search(body):
            body = body[: e.start()]
        names = _introduced(body)
        if len(names) > 2:  # the parties are named in one sentence
            stop = next(
                (e.end() for e in _SENTENCE_END.finditer(body) if e.start() >= names[1][2]), len(body)
            )
            names = [n for n in names if n[1] < stop]
        names = [(n, a + m.end(), b + m.end()) for n, a, b in names][:12]
        good = sum(1 for n, _, _ in names if _HAS_SUFFIX.search(n) or _PERSON.fullmatch(n))
        if len(best) >= 2:
            break
        if (min(good, 2), -m.start()) > (min(len(best), 2), 0) and good:
            best = names
    if len(best) < 2:  # a letter: the parties are the ones that sign
        for m in _SIGNED_BY.finditer(whole.text):
            name = _clean_party(_BEFORE_SIGNATURE.sub("", m["n"]))
            if name and all(not _same(name, f[0]) for f in best):
                at = whole.text.find(name, m.start())
                best = [*best, (name, at, at + len(name))]
    if not best:
        return None
    ev = tuple(dict.fromkeys(e for _, a, b in best for e in whole.cite(a, b)))
    return Candidate([n for n, _, _ in best], "found", ev)


def _same(a: str, b: str) -> bool:
    x, y = (re.sub(r"\W", "", s).lower() for s in (a, b))
    return x in y or y in x


# ---------------------------------------------------------------- reduce

_CHANGED = re.compile(
    r"\b(?:Sections?|Articles?|Clauses?|Paragraphs?)\s+(?P<n>\d+(?:\.\d+)*(?:(?:,| and"
    r"|, and) \d+(?:\.\d+)*)*)"
    r"(?=[^.;]{0,200}?\b(?:amended|deleted|replaced|restated|modified"
    r"|supplemented)\b)",
    re.I,
)


def changed_sections(part: Part) -> list[str]:
    """Sections of the agreement that an amendment says it changes."""
    text = " ".join(_one_line(b["text"]) for b in part.blocks)
    # A full stop inside "Section 5.2" must not end the search for "is amended".
    return sorted({n for m in _CHANGED.finditer(text) for n in re.findall(r"\d+(?:\.\d+)*", m["n"])})


def merge(
    parts: list[Part], read: list[dict[str, Candidate]], names: tuple[str, ...]
) -> tuple[dict[str, Candidate], list[dict[str, Any]]]:
    """An amendment overrides the agreement and earlier amendments; an exhibit only fills gaps."""
    blocks = {b["block_id"]: b for p in parts for b in p.blocks}
    order = list(_by_precedence(parts, read))
    structure = section_map(parts)
    for rank, i in enumerate(order, 1):
        structure[i]["precedence"] = rank
        if parts[i].kind == AMENDMENT:
            structure[i]["changes"] = changed_sections(parts[i])
    fields: dict[str, Candidate] = {}
    for name in names:
        ranked = [i for i in order if name in read[i]]
        if name in NOT_AMENDED:  # the first text in the file, the agreement itself, names it
            ranked.sort(key=lambda i: (i != 0, parts[i].kind != BODY))
            if name != "parties":  # "not found" is better than the title or date of another text
                ranked = [i for i in ranked if i == 0 or parts[i].kind != AMENDMENT]
        if not ranked:
            fields[name] = Candidate([] if name == "parties" else None, "not_found")
            continue
        top, others = ranked[0], ranked[1:]
        c = read[top][name]
        origin = _origin(parts[top], c, blocks)
        if parts[top].kind == AMENDMENT and name not in NOT_AMENDED:
            old = next((i for i in others if _differs(name, c, read[i][name])), None)
            if old is not None:
                prev = read[old][name]
                origin["replaces"] = {**_origin(parts[old], prev, blocks), "value": prev.value}
        elif name in COMPARED and parts[top].kind == BODY:
            origin["differs"] = [
                {**_origin(parts[i], read[i][name], blocks), "value": read[i][name].value}
                for i in others
                if parts[i].kind == EXHIBIT and _differs(name, c, read[i][name])
            ]
        # The amendment changes the section this value stands in, but no new value could be read from it.
        if parts[top].kind == BODY and name not in NOT_AMENDED:
            path = {n for e in c.evidence for n in blocks[e.block_id]["section_path"]}
            origin["changed_by"] = [s["title"] for s in structure if path & set(s.get("changes", []))]
        fields[name] = replace(c, origin={k: v for k, v in origin.items() if v})
    return fields, structure


def _by_precedence(parts: list[Part], read: list[dict[str, Candidate]]) -> Iterator[int]:
    amendments = [i for i, p in enumerate(parts) if p.kind == AMENDMENT]

    def when(i: int) -> str | None:
        c = read[i].get("effective_date")
        return parse_date(str(c.value))[0] if c else None

    dates = [when(i) for i in amendments]
    if all(dates):  # usually bound in order, but the dates decide
        amendments.sort(key=lambda i: (when(i) or "", i))
    yield from reversed(amendments)
    for kind in (BODY, EXHIBIT):
        yield from (i for i, p in enumerate(parts) if p.kind == kind)


def _origin(part: Part, c: Candidate, blocks: dict[str, dict[str, Any]]) -> dict[str, Any]:
    b = blocks.get(c.evidence[0].block_id) if c.evidence else None
    return {
        "kind": part.kind,
        "part": part.title or None,
        "section": b["section_path"][-1] if b and b["section_path"] else None,
        "page": b["page_no"] if b else None,
    }


def _differs(name: str, a: Candidate, b: Candidate) -> bool:
    if name == "expiration_date":
        return parse_date(str(a.value))[0] != parse_date(str(b.value))[0]
    if name in ("term", "renewal_notice_days"):
        return parse_duration(str(a.value)) != parse_duration(str(b.value))
    return _one_line(str(a.value)).lower() != _one_line(str(b.value)).lower()


def extract_contract(ir: dict[str, Any]) -> Extraction:
    parts = split_parts(ir)
    names = field_names("contract")
    if not parts:
        return Extraction(
            "contract", {n: Candidate([] if n == "parties" else None, "not_found") for n in names}
        )
    fields, structure = merge(parts, [read_part(p) for p in parts], names)
    return Extraction("contract", fields, structure=structure)
