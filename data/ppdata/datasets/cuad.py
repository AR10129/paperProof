"""CUAD v1 — 510 commercial contracts, 41 lawyer-annotated clause categories. CC BY 4.0."""

from __future__ import annotations

import csv
import hashlib
import json
import re
import shutil
import zipfile
from collections import defaultdict
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

from ppdata import paths
from ppdata.cases import EvalCase
from ppdata.datasets.common import Artifact, fetch
from ppdata.hashing import sha256_file
from ppdata.http import PoliteClient

SOURCE = "cuad"
ANSWERS = "master_clauses.csv"
LICENSE = "CC BY 4.0 (The Atticus Project, Zenodo 4595826)"
ARTIFACTS = [
    Artifact(
        "cuad/CUAD_v1.zip",
        "https://zenodo.org/records/4595826/files/CUAD_v1.zip?download=1",
        md5="c38f490a984420b8a62600db401fafd5",
        approx_bytes=106_000_000,
    )
]


def download(client: PoliteClient, manifest: dict[str, Any]) -> None:
    z = fetch(ARTIFACTS[0], client, manifest)
    out = paths.raw_dir() / "cuad"
    if not all((out / "CUAD_v1" / n).exists() for n in ("CUAD_v1.json", ANSWERS)):
        with zipfile.ZipFile(z) as zf:
            for info in zf.infolist():
                name = info.filename
                if (
                    info.is_dir()
                    or "__MACOSX" in name
                    or not name.endswith((".pdf", ".PDF", "CUAD_v1.json", ANSWERS))
                ):
                    continue
                target = out / _safe_relpath(name)
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as src, target.open("wb") as dst:
                    shutil.copyfileobj(src, dst)


def _date(s: str) -> str | None:
    """ "5/22/00" -> ISO. Dates with blanks ("[]/[]/2020") and "perpetual" are None."""
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{2}|\d{4})", s.strip())
    if not m:
        return None
    year = int(m[3])
    if year < 100:  # contracts here were signed between 1990 and 2020 and can run for decades
        year += 2000 if year < 70 else 1900
    try:
        return date(year, int(m[1]), int(m[2])).isoformat()
    except ValueError:
        return None


def _printed(iso: str, text: str) -> bool:
    """Whether the marked clause shows this date, and not only a duration it was computed from."""
    d = date.fromisoformat(iso)
    day, month = rf"0?{d.day}(?:st|nd|rd|th)?", d.strftime("%B")
    words = rf"{month}\s+{day}\b|\b{day}\s+(?:day\s+of\s+)?{month}"
    numbers = rf"\b0?{d.month}[/-]0?{d.day}[/-](?:{d.year}|{d.year % 100:02d})\b|{iso}"
    return re.search(rf"(?:{words}).{{0,6}}{d.year}|{numbers}", text, re.I | re.S) is not None


def _days(s: str) -> int | None:
    m = re.fullmatch(r"(\d+) (day|month|year)s?", s.strip().lower())
    return int(m[1]) * {"day": 1, "month": 30, "year": 365}[m[2]] if m else None


_NOT_A_NAME = re.compile(
    r"(?:individually|collectively|each of|\[|you$|franchisee$|the (?:seller|buyer|individual|undersigned)"
    r"|[A-Z][a-z]+ and [A-Z][a-z]+$)",
    re.I,
)


def _listed(short: str, names: list[str]) -> bool:
    return any(_norm(short) in _norm(n) for n in names)


def answers(row: dict[str, str]) -> dict[str, Any]:
    """The annotators' normalized answers, which say more than the marked text: names, not "Supplier"."""
    out: dict[str, Any] = {}
    names = [re.split(r"\s*[(\ufffd]", p)[0].strip(" ,") for p in row["Parties-Answer"].split(";")]
    names = [n for n in names if len(n) > 2 and not _NOT_A_NAME.match(n)]
    # "CytoDyn and Vyera" ("Parties") repeats two names already listed.
    alone = [n for n in names if " and " not in n]
    names = [n for n in names if n in alone or not all(_listed(x, alone) for x in n.split(" and "))]
    if names:
        out["parties"] = list(dict.fromkeys(names))
    extra: dict[str, Any] = {}
    stated = row["Effective Date-Answer"] or row["Agreement Date-Answer"]
    for name, answer in (("effective_date", stated), ("expiration_date", row["Expiration Date-Answer"])):
        if (d := _date(answer)) and name == "expiration_date" and not _printed(d, row["Expiration Date"]):
            extra["expiration_date_computed"] = d  # "two years from the Effective Date"
        elif d:
            out[name] = d
        elif answer.strip():  # blanks to fill in, "perpetual"
            extra[f"{name}_raw"] = answer.strip()
    if notice := row["Notice Period To Terminate Renewal- Answer"].strip():
        days = _days(notice)
        extra.update({"renewal_notice_days": days} if days else {"renewal_notice_raw": notice})
    return {**out, "extra": extra}


def _answer_rows(path: Path) -> dict[str, dict[str, str]]:
    with path.open(encoding="utf-8", errors="replace", newline="") as f:
        return {_norm(r["Filename"].rsplit(".", 1)[0]): r for r in csv.DictReader(f)}


def _safe_relpath(name: str) -> Path:
    """Zip member -> safe relative path: no traversal, whitespace collapsed, short enough for Windows."""
    parts = [re.sub(r"\s+", " ", seg).strip().rstrip(".") for seg in name.split("/")]
    parts = [seg for seg in parts if seg and seg not in {".", ".."}]
    stem, dot, ext = parts[-1].rpartition(".")
    if len(parts[-1]) > 120:
        parts[-1] = f"{stem[:110].rstrip()}.{ext}" if dot else parts[-1][:120]
    return Path(*parts)


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def ground_truth(paragraphs: list[dict[str, Any]]) -> dict[str, Any]:
    clauses: dict[str, list[str]] = defaultdict(list)
    for para in paragraphs:
        for qa in para["qas"]:
            category = qa["id"].rsplit("__", 1)[-1]
            for ans in qa.get("answers", []):
                t = ans["text"].strip()
                if t and t not in clauses[category]:
                    clauses[category].append(t)
    gt: dict[str, Any] = {"clauses": dict(sorted(clauses.items()))}
    if clauses.get("Parties"):
        gt["parties"] = clauses["Parties"]
    if clauses.get("Governing Law"):
        gt["governing_law"] = clauses["Governing Law"][0]
    if clauses.get("Document Name"):
        gt["title"] = clauses["Document Name"][0]
    return gt


def convert() -> Iterator[EvalCase]:
    root = paths.raw_dir() / "cuad" / "CUAD_v1"
    pdfs: dict[str, Path] = {_norm(p.stem): p for p in root.rglob("*") if p.suffix.lower() == ".pdf"}
    data = json.loads((root / "CUAD_v1.json").read_text(encoding="utf-8"))["data"]
    rows = _answer_rows(root / ANSWERS)
    missing = 0
    for entry in data:
        key = _norm(entry["title"])
        pdf = pdfs.get(key)
        if pdf is None:  # names truncated on extraction (_safe_relpath) match by prefix
            cands = [p for k, p in pdfs.items() if len(k) >= 60 and key.startswith(k)]
            pdf = cands[0] if len(cands) == 1 else None
        if pdf is None:
            missing += 1
            continue
        row = rows.get(key) or next(
            (r for k, r in rows.items() if len(k) >= 60 and (key.startswith(k) or k.startswith(key))), None
        )
        safe = re.sub(r"[^A-Za-z0-9._-]", "_", entry["title"])
        doc_key = (
            safe
            if len(safe) <= 100
            else f"{safe[:90]}_{hashlib.sha256(entry['title'].encode()).hexdigest()[:8]}"
        )
        yield EvalCase(
            doc_id=f"{SOURCE}:{doc_key}",
            source=SOURCE,
            doc_type="contract",
            file_path=paths.rel(pdf),
            sha256=sha256_file(pdf),
            ground_truth={
                **ground_truth(entry["paragraphs"]),
                **(answers(row) if row else {}),
            },
            gt_quality="gold",
            split="dev",
            meta={"page_kind": "unknown", "group": doc_key, "license": LICENSE},
        )
    if missing:
        print(f"cuad: {missing} JSON entries without a matching PDF were skipped")
