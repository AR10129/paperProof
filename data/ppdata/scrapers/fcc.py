"""FCC Public Inspection Files scraper (publicfiles.fcc.gov documented JSON API).

Political-file folders of TV/FM/AM stations hold real invoices, orders and contracts from many
billing systems. We sample many stations, ≤ MAX_PER_STATION files each, from recent years, and
exclude every station that appears in Deepform's labeled data (source-level separation).
API terms: https://www.fcc.gov/developer/api-terms-of-service (attribution to the FCC).
"""

from __future__ import annotations

import random
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from ppdata import paths
from ppdata.hashing import sha256_file
from ppdata.http import FetchError, PoliteClient
from ppdata.scrapers.common import Candidate, holdout_files_dir

API = "https://publicfiles.fcc.gov/api"
TERMS = (
    "FCC public inspection file (public record); API terms https://www.fcc.gov/developer/api-terms-of-service"
)
SERVICES = ("tv", "fm", "am")
YEARS = ("2026", "2025")  # prefer documents after the LLMs' knowledge cutoffs
MAX_PER_STATION = 2
CONTRACT_SHARE = 0.45  # of FCC candidates; the rest invoices
MAX_FOLDER_VISITS = 12  # per station, bounds requests spent on stations with empty folders
MAX_BYTES = 15 * 1024 * 1024
INVOICE_RE = re.compile(r"invoice|\binv[\s_\-.]?\d|billing|statement", re.I)
CONTRACT_RE = re.compile(r"contract|order|agreement|\bnab\b|pb[\s_\-]?18|request.for", re.I)


def base_callsign(cs: str) -> str:
    """'WKRG-TV' / 'WKRG-DT' / 'WKRG' -> 'WKRG' (sources disagree on service suffixes)."""
    return re.sub(r"-(TV|DT|FM|AM|LD|CD|LP|CA|FM\d*)$", "", cs.strip().upper())


def classify_name(name: str) -> str | None:
    if INVOICE_RE.search(name):
        return "invoice"
    if CONTRACT_RE.search(name):
        return "contract"
    return None


def facilities(client: PoliteClient) -> list[dict[str, Any]]:
    out = []
    for svc in SERVICES:
        data = client.get(f"{API}/service/{svc}/facility/getall").json()
        for f in data["results"]["facilityList"]:
            if str(f.get("activeInd", "Y")).upper() == "Y" and f.get("callSign"):
                out.append({"id": str(f["id"]), "callSign": f["callSign"].upper(), "service": svc})
    return out


def _folder(client: PoliteClient, folder_id: str, entity_id: str) -> dict[str, Any]:
    folder: dict[str, Any] = client.get(
        f"{API}/manager/folder/id/{folder_id}.json", params={"entityId": entity_id}
    ).json()["folder"]
    return folder


def station_files(client: PoliteClient, fac: dict[str, Any], rng: random.Random) -> Iterator[dict[str, Any]]:
    """Yield matching PDF file records from a station's recent political files (random walk)."""
    roots = (
        client.get(
            f"{API}/manager/folder/parentFolders.json",
            params={"entityId": fac["id"], "sourceService": fac["service"]},
        )
        .json()
        .get("folders", [])
    )
    pol = next((f for f in roots if f.get("folder_name") == "Political Files"), None)
    if pol is None:
        return
    top = _folder(client, pol["entity_folder_id"], fac["id"])
    stack = [s for s in top.get("subfolders", []) if s.get("folder_name") in YEARS]
    stack.sort(key=lambda s: s["folder_name"])  # pop() takes the most recent year first
    visits = 1
    while stack and visits < MAX_FOLDER_VISITS:
        node = _folder(client, stack.pop()["entity_folder_id"], fac["id"])
        visits += 1
        files = [
            f
            for f in node.get("files", [])
            if str(f.get("file_extension", "")).lower() == "pdf"
            and classify_name(f.get("file_name", ""))
            and int(f.get("file_size") or 0) <= MAX_BYTES
        ]
        rng.shuffle(files)
        for f in files:
            yield {**f, "folder_path": node.get("folder_path", "")}
        subs = node.get("subfolders", [])
        rng.shuffle(subs)
        stack.extend(subs[:4])


def scrape(
    client: PoliteClient, target: int, seed: int, exclude_callsigns: set[str], existing: dict[str, Candidate]
) -> Iterator[Candidate]:
    rng = random.Random(seed)
    excluded = {base_callsign(c) for c in exclude_callsigns}
    facs = [f for f in facilities(client) if base_callsign(f["callSign"]) not in excluded]
    rng.shuffle(facs)
    # TV stations hold far more political ads than radio: visit ~3 TV per radio station.
    tv = [f for f in facs if f["service"] == "tv"]
    radio = [f for f in facs if f["service"] != "tv"]
    facs = [f for i in range(max(len(tv), len(radio))) for f in (tv[3 * i : 3 * i + 3] + radio[i : i + 1])]
    fcc_have = [c for c in existing.values() if c.source == "fcc"]
    have = len(fcc_have)
    n_contract = sum(c.doc_type_hint == "contract" for c in fcc_have)
    max_contract = round(target * CONTRACT_SHARE)
    seen_stations = {c.group for c in fcc_have}
    out_dir = holdout_files_dir() / "fcc"
    for fac in facs:
        if have >= target:
            return
        if fac["callSign"] in seen_stations:
            continue
        got = 0
        try:
            # Political files are mostly orders/NAB forms: collect the station's matches, invoices first.
            found = list(station_files(client, fac, rng))
            found.sort(key=lambda f: classify_name(f["file_name"]) != "invoice")
            for f in found:
                cand_id = f"fcc:{f['file_id']}"
                is_contract = classify_name(f["file_name"]) == "contract"
                if cand_id in existing or (is_contract and n_contract >= max_contract):
                    continue
                url = f"{API}/manager/download/{f['folder_id']}/{f['file_manager_id']}.pdf"
                dest = out_dir / f"{f['file_id']}.pdf"
                client.get(url, dest=dest)
                if dest.read_bytes()[:5] != b"%PDF-":
                    dest.unlink()
                    continue
                yield Candidate(
                    cand_id=cand_id,
                    source="fcc",
                    url=url,
                    retrieved_at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    sha256=sha256_file(dest),
                    bytes=dest.stat().st_size,
                    file_path=paths.rel(dest),
                    doc_type_hint=classify_name(f["file_name"]) or "other",
                    group=fac["callSign"],
                    published=str(f.get("create_ts") or "")[:10] or None,
                    terms=TERMS,
                    meta={
                        "station": fac["callSign"],
                        "service": fac["service"],
                        "entity_id": fac["id"],
                        "file_name": f["file_name"],
                        "folder_path": f["folder_path"],
                    },
                )
                have += 1
                got += 1
                n_contract += is_contract
                if got >= MAX_PER_STATION or have >= target:
                    break
        except FetchError as e:
            print(f"fcc {fac['callSign']}: {e}")
        seen_stations.add(fac["callSign"])
