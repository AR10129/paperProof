"""Questions with known answers, asked of the real index and the real models (EVAL_PLAN §3).

Contracts: CUAD says for each of its categories which text answers it, or that nothing does.
Invoices and receipts: the labelled fields. Wordings are in evals/qa/questions.v2.json.
Needs Postgres with pgvector (PP_TEST_ADMIN_DATABASE_URL) and the models (PP_QA_MODELS_DIR).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from rapidfuzz import fuzz

from paperproof_worker.qa import answer, index
from paperproof_worker.qa.chunk import chunk_document
from paperproof_worker.qa.models import Models
from paperproof_worker.qa.search import Found, Scope
from paperproof_worker.stages.understand import as_json
from paperproof_worker.validate.ground import value_in_quote
from ppeval import cases, paths
from ppeval.cases import Case
from ppeval.confidence import WRONG_LABELS
from ppeval.pipeline import ValidatedRules

TENANT = "ten_eval"
MAX_ABSENT = 8  # questions per contract that it does not answer


@dataclass(frozen=True)
class Question:
    doc_id: str
    source: str
    doc_type: str
    topic: str  # CUAD category or field name
    text: str
    answers: tuple[str, ...]  # empty: the document does not answer it
    collection: bool = False  # asked of all documents, with the name of the one that is meant


def _h(*s: str) -> int:
    return int(hashlib.sha256(":".join(s).encode()).hexdigest(), 16)


def wordings(version: int = 2) -> dict[str, Any]:
    p = paths.repo_root() / "evals" / "qa" / f"questions.v{version}.json"
    out: dict[str, Any] = json.loads(p.read_text(encoding="utf-8"))
    return out


def questions(todo: list[Case]) -> list[Question]:
    """One wording per topic and document, chosen by hash: the same question in every run."""
    w = wordings()
    out: list[Question] = []
    for c in todo:
        kind = c.extraction_type
        side = "dev" if c.split == "dev" else "test"

        def ask(
            topic: str, texts: list[str], answers: tuple[str, ...], c: Case = c, k: Any = kind
        ) -> Question:
            return Question(
                c.doc_id, c.source, str(k), topic, texts[_h(c.doc_id, topic) % len(texts)], answers
            )

        if c.source == "cuad":
            labels = c.ground_truth["clauses"]
            got = [ask(t, v[side], tuple(labels.get(t) or ())) for t, v in w["contract"].items()]
            absent = sorted((q for q in got if not q.answers), key=lambda q: _h(c.doc_id, q.topic, "absent"))
            out += [q for q in got if q.answers] + absent[:MAX_ABSENT]
        elif kind in ("invoice", "receipt"):
            for f, v in w[kind].items():
                value = c.ground_truth.get(f)
                if value is None and not (c.source == "synthetic" and f in c.ground_truth):
                    continue  # not labelled, which is not the same as absent
                text = value["amount"] if isinstance(value, dict) else value
                out.append(ask(f, v[side], (str(text),) if text else ()))
            out.append(ask("wrong_document", w["wrong_document"][side], ()))
        else:
            continue
        out += _of_all_documents(c, [q for q in out if q.doc_id == c.doc_id and q.topic != "wrong_document"])
        out.append(ask("outside", w["outside"][side], ()))
    return out


_COMPANY = re.compile(r"\b(Inc|LLC|Ltd|Limited|Corp|Corporation|Company|Co|L\.P|PLC|GmbH|AG)\b\.?", re.I)


def _of_all_documents(c: Case, asked: list[Question]) -> list[Question]:
    """Two of the questions again, this time without saying which document to look in."""
    gt = c.ground_truth
    if c.source == "cuad":
        title, parties = (gt["clauses"].get(k) for k in ("Document Name", "Parties"))
        # A company, not its role: "the agreement with Consultant" could be any of several.
        company = next((p for p in parties or [] if _COMPANY.search(p)), None)
        name = f"the {title[0]} with {company}" if title and company else ""
        nobody = ""
    else:
        name = f"invoice {gt['invoice_number']}" if gt.get("invoice_number") else ""
        # The same number with two digits changed: no such invoice.
        nobody = "invoice " + str(gt.get("invoice_number"))[:-2] + "ZZ"
        asked = [q for q in asked if q.topic != "invoice_number"]
    if not name:
        return []
    chosen = sorted((q for q in asked if q.answers), key=lambda q: _h(c.doc_id, q.topic, "all"))[:2]
    out = [replace(q, text=f"{q.text} In {name}.", collection=True) for q in chosen]
    if nobody and chosen:
        out.append(replace(chosen[0], text=f"{chosen[0].text} In {nobody}.", answers=(), collection=True))
    return out


# ---------------------------------------------------------------- right or wrong


def _key(s: str) -> str:
    return re.sub(r"[^a-z0-9$%€£]+", " ", s.lower()).strip()


def supports(q: Question, quote: str) -> bool:
    """Does this text hold the labelled answer?"""
    if q.doc_type != "contract":
        tight = re.sub(r"\s", "", quote.lower())  # OCR prints "60days"
        return any(
            value_in_quote(q.topic, a, quote) or (len(a) > 4 and re.sub(r"\s", "", a.lower()) in tight)
            for a in q.answers
        )
    got = _key(quote)
    for a in q.answers:
        want = _key(re.sub(r"<omitted>", " ", a, flags=re.I))
        short, long = sorted((want, got), key=len)
        if not short:
            continue
        if f" {short} " in f" {long} ":
            return True
        if len(short) >= 25 and fuzz.partial_ratio(short, long) >= 88:
            return True
    return False


# ---------------------------------------------------------------- database


@contextmanager
def database(split: str = "dev") -> Iterator[psycopg.Connection[Any]]:
    """A database of its own, kept between runs: indexing takes minutes, asking does not."""
    admin = os.environ["PP_TEST_ADMIN_DATABASE_URL"]
    name = "pp_qa_eval_" + hashlib.sha256(index.INDEX_VERSION.encode()).hexdigest()[:8]
    if split != "dev":  # "all documents" must not mean those of dev too
        name += "_test"
    with psycopg.connect(admin, autocommit=True) as c:
        new = not c.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone()
        if new:
            c.execute(f'CREATE DATABASE "{name}"')
    url = make_conninfo(**{**conninfo_to_dict(admin), "dbname": name})  # type: ignore[arg-type]
    with psycopg.connect(url, autocommit=True, row_factory=dict_row) as c:
        if new:
            for f in sorted((paths.repo_root() / "migrations").glob("*.up.sql")):
                c.execute(f.read_text(encoding="utf-8"))
            c.execute("INSERT INTO tenants (id, name) VALUES (%s, 'eval')", (TENANT,))
        yield c


def fill(
    conn: psycopg.Connection[Any], todo: list[Case], load: Callable[[Case], dict[str, Any]], models: Models
) -> list[str]:
    """Index and extract what is not there yet. Returns the documents that could not be parsed."""
    failed = []
    have = {r["id"] for r in conn.execute("SELECT id FROM documents")}
    with_fields = """SELECT DISTINCT s.document_id AS id FROM sub_documents s
                       JOIN extractions e ON e.sub_document_id = s.id"""
    read = {r["id"] for r in conn.execute(with_fields)}
    pipeline = ValidatedRules()
    for n, c in enumerate(todo, 1):
        if c.doc_id in have and c.doc_id in read:
            continue
        ir, kind = load(c)["ir"], c.extraction_type
        if ir is None or kind is None:
            failed.append(c.doc_id)
            continue
        sub = f"sub:{c.doc_id}"
        if c.doc_id not in have:
            chunks = [(sub, i, k) for i, k in enumerate(chunk_document(ir, kind))]
            vectors = models.embed([index.with_heading(k.part, k.text) for _, _, k in chunks])
            sha = hashlib.sha256(c.doc_id.encode()).hexdigest()
            with conn.transaction(), conn.cursor() as cur:
                cur.execute(
                    """INSERT INTO documents (id, tenant_id, sha256, original_filename, mime, size_bytes,
                                              raw_key, status, index_status, index_version)
                       VALUES (%s, %s, %s, %s, 'application/pdf', 1, '-', 'finalized', 'ready', %s)""",
                    (c.doc_id, TENANT, sha, c.doc_id, index.INDEX_VERSION),
                )
                cur.execute(
                    """INSERT INTO sub_documents (id, tenant_id, document_id, page_start, page_end, doc_type,
                                                  doc_type_confidence, doc_type_source)
                       VALUES (%s, %s, %s, 1, %s, %s, 1, 'heuristic')""",
                    (sub, TENANT, c.doc_id, len(ir["pages"]), kind),
                )
                index.insert(cur, TENANT, c.doc_id, chunks, vectors)
        with conn.transaction(), conn.cursor() as cur:
            for name, f in pipeline.run(ir, kind)[1].fields.items():
                cur.execute(
                    """INSERT INTO extractions (id, tenant_id, sub_document_id, field, value, raw_value,
                                                status, evidence, origin)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    (f"{sub}:{name}", TENANT, sub, name, as_json(f.value), as_json(f.raw_value), f.status,
                     Jsonb(f.evidence), as_json(f.origin)),
                )  # fmt: skip
        print(f"[{n}/{len(todo)}] {c.doc_id}", file=sys.stderr, flush=True)
    return failed


def load_cases(names: list[str], limit: int = 0) -> list[Case]:
    """`limit`: at most this many invoices and as many receipts. Always the same ones."""
    out: dict[str, Case] = {}
    for name in names:
        split, subset = name.split("/", 1)
        out.update({c.doc_id: c for c in cases.load_subset(split, subset) if c.doc_id not in WRONG_LABELS})
    if not limit:
        return list(out.values())
    kept: Counter[str | None] = Counter()
    todo = []
    for c in sorted(out.values(), key=lambda c: _h(c.doc_id)):
        kept[c.extraction_type] += 1
        if c.extraction_type == "contract" or kept[c.extraction_type] <= limit:
            todo.append(c)
    return todo


# ---------------------------------------------------------------- asking


def ask(conn: psycopg.Connection[Any], q: Question, models: Models) -> dict[str, Any]:
    """Everything that is needed to score the question, with another threshold too."""
    scope = Scope() if q.collection else Scope((q.doc_id,))
    start = time.perf_counter()
    with conn.cursor() as cur:
        found, ranked = answer.retrieve(cur, q.text, scope, models)
        top = ranked[: answer.READ]
        fields = answer.from_fields(cur, q.text, top, models)
        seconds = time.perf_counter() - start
        passages = answer.from_passages(q.text, top, models, -1e9)
    seconds = seconds if fields else time.perf_counter() - start  # as in production: one or the other

    def gold(document: str, text: str) -> bool:
        return document == q.doc_id and supports(q, text)

    def arm(passages: list[Found]) -> int | None:
        """Rank of the first passage with the answer, from 1."""
        return next((n for n, f in enumerate(passages, 1) if gold(f.document_id, f.text)), None)

    cited = [
        {"way": way, "score": c.score, "quote": c.quote, "short": c.highlight, "field": c.field,
         "document": c.document_id, "right": gold(c.document_id, c.quote)}
        for way, cs in (("field", fields), ("passage", passages))
        for c in cs
    ]  # fmt: skip
    return {
        "question": asdict(q),
        "ranks": {
            "words": arm(sorted((f for f in found if f.by_words), key=lambda f: f.by_words or 0)),
            "meaning": arm(sorted((f for f in found if f.by_meaning), key=lambda f: f.by_meaning or 0)),
            "both": arm(found),
            "reranked": arm([f for _, f, _ in ranked]),
        },
        "cited": cited,
        "seconds": round(seconds, 3),
    }


def respond(
    row: dict[str, Any], least: float = answer.REFUSE_BELOW, fields: bool = True
) -> list[dict[str, Any]]:
    """The citations production gives for a recorded question."""
    by = {w: [c for c in row["cited"] if c["way"] == w] for w in ("field", "passage")}
    chosen = (by["field"] if fields else []) or [c for c in by["passage"] if c["score"] >= least]
    return chosen[: answer.CITATIONS]


def summary(
    rows: list[dict[str, Any]], least: float = answer.REFUSE_BELOW, fields: bool = True
) -> dict[str, dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        q = r["question"]
        groups[f"{q['doc_type']}, all documents" if q["collection"] else q["doc_type"]].append(r)
    out = {}
    for name, rs in sorted(groups.items()):
        yes = [r for r in rs if r["question"]["answers"]]
        no = [r for r in rs if not r["question"]["answers"]]
        got = [(respond(r, least, fields), r) for r in yes]
        answered = [c for c, _ in got if c]
        cites = [c for cs in answered for c in cs]
        out[name] = {
            "answerable": len(yes),
            "unanswerable": len(no),
            "right": _ratio(sum(c[0]["right"] for c in answered), len(yes)),
            "right_when_answered": _ratio(sum(c[0]["right"] for c in answered), len(answered)),
            "right_in_any_citation": _ratio(sum(any(x["right"] for x in c) for c in answered), len(yes)),
            "citation_precision": _ratio(sum(c["right"] for c in cites), len(cites)),
            "refused_wrongly": _ratio(len(yes) - len(answered), len(yes)),
            "refused_rightly": _ratio(sum(not respond(r, least, fields) for r in no), len(no)),
            "recall": {
                arm: {
                    k: _ratio(sum((r["ranks"][arm] or 999) <= k for r in yes), len(yes)) for k in (1, 5, 10)
                }
                for arm in ("words", "meaning", "both", "reranked")
            },
            "seconds_median": sorted(r["seconds"] for r in rs)[len(rs) // 2],
            "seconds_p95": sorted(r["seconds"] for r in rs)[int(len(rs) * 0.95)],
        }
    return out


def markdown(rows: list[dict[str, Any]]) -> str:
    def pct(v: float | None) -> str:
        return "–" if v is None else f"{100 * v:.1f}"

    s, plain = summary(rows), summary(rows, fields=False)
    out = ["| | answerable | right | right when answered | citations right | not answerable | refused |",
           "|---|--:|--:|--:|--:|--:|--:|"]  # fmt: skip
    for name, x in s.items():
        cells = [x["answerable"], pct(x["right"]), pct(x["right_when_answered"]),
                 pct(x["citation_precision"]),
                 x["unanswerable"], pct(x["refused_rightly"])]  # fmt: skip
        out.append(f"| {name} | " + " | ".join(map(str, cells)) + " |")
    out += ["", "Is the answer among the first k passages (recall@k)?", "",
            "| | words @5 | @10 | meaning @5 | @10 | both @5 | @10 | reranked @5 | @10 |",
            "|---|" + "--:|" * 8]  # fmt: skip
    for name, x in s.items():
        cells = [pct(x["recall"][a][k]) for a in ("words", "meaning", "both", "reranked") for k in (5, 10)]
        out.append(f"| {name} | " + " | ".join(cells) + " |")
    out += ["", "Without the extracted fields (only the reading model):", "",
            "| | right | right when answered | refused rightly | seconds, median | p95 |",
            "|---|--:|--:|--:|--:|--:|"]  # fmt: skip
    for name, x in plain.items():
        cells = [pct(x["right"]), pct(x["right_when_answered"]), pct(x["refused_rightly"]),
                 s[name]["seconds_median"], s[name]["seconds_p95"]]  # fmt: skip
        out.append(f"| {name} | " + " | ".join(map(str, cells)) + " |")
    return "\n".join(out) + "\n"


def _ratio(a: int, b: int) -> float | None:
    return round(a / b, 3) if b else None


def run(
    names: list[str], limit: int, out: Path, load: Callable[[Case], dict[str, Any]], models: Models
) -> list[dict[str, Any]]:
    """Ask everything and write one line per question. Goes on where an interrupted run stopped."""
    todo = load_cases(names, limit)
    rows = [json.loads(x) for x in out.read_text(encoding="utf-8").splitlines()] if out.exists() else []
    done = {(r["question"]["doc_id"], r["question"]["text"]) for r in rows}
    with database(names[0].split("/")[0]) as conn, out.open("a", encoding="utf-8") as f:
        failed = set(fill(conn, todo, load, models))
        if failed:
            print(f"not parsed, so not asked: {sorted(failed)}", file=sys.stderr)
        open_ = [q for q in questions(todo) if q.doc_id not in failed and (q.doc_id, q.text) not in done]
        for n, q in enumerate(open_):
            rows.append(ask(conn, q, models))
            f.write(json.dumps(rows[-1], ensure_ascii=False) + "\n")
            f.flush()
            if n % 50 == 0:
                print(f"{n}/{len(open_)}", file=sys.stderr, flush=True)
    return rows
