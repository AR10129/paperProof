from __future__ import annotations

import random
from pathlib import Path
from typing import Any

import httpx

from ppdata.http import PoliteClient
from ppdata.scrapers import fcc, ucsf


def test_classify_names() -> None:
    assert fcc.classify_name("Invoice_12345_WXYZ.pdf") == "invoice"
    assert fcc.classify_name("INV-9921.pdf") == "invoice"
    assert fcc.classify_name("Sales-Order_555.pdf") == "contract"
    assert fcc.classify_name("NAB Form PB-18.pdf") == "contract"
    assert fcc.classify_name("Political File Disclosure.pdf") is None
    assert fcc.base_callsign("wkrg-tv") == fcc.base_callsign("WKRG") == "WKRG"
    assert ucsf.pdf_url("XSHY0000").endswith("/x/s/h/y/xshy0000/xshy0000.pdf")


def fake_fcc(req: httpx.Request) -> httpx.Response:
    p = req.url.path
    if p == "/robots.txt":
        return httpx.Response(404)
    if p.endswith("parentFolders.json"):
        return httpx.Response(
            200, json={"folders": [{"folder_name": "Political Files", "entity_folder_id": "pol"}]}
        )
    folders: dict[str, Any] = {
        "pol": {
            "subfolders": [
                {"folder_name": "2020", "entity_folder_id": "old"},
                {"folder_name": "2026", "entity_folder_id": "y26"},
            ],
            "files": [],
        },
        "y26": {
            "folder_path": "Political Files/2026",
            "subfolders": [{"folder_name": "Federal", "entity_folder_id": "fed"}],
            "files": [],
        },
        "fed": {
            "folder_path": "Political Files/2026/Federal",
            "subfolders": [],
            "files": [
                {
                    "file_id": "f1",
                    "file_name": "Invoice_1.pdf",
                    "file_extension": "pdf",
                    "file_size": "100",
                    "folder_id": "fed",
                    "file_manager_id": "m1",
                    "create_ts": "2026-02-01T00:00:00",
                },
                {
                    "file_id": "f2",
                    "file_name": "Disclosure.pdf",
                    "file_extension": "pdf",
                    "file_size": "100",
                    "folder_id": "fed",
                    "file_manager_id": "m2",
                },
                {
                    "file_id": "f3",
                    "file_name": "Contract.docx",
                    "file_extension": "docx",
                    "file_size": "100",
                    "folder_id": "fed",
                    "file_manager_id": "m3",
                },
            ],
        },
    }
    fid = p.rsplit("/", 1)[-1].removesuffix(".json")
    assert fid != "old", "years outside YEARS must not be visited"
    return httpx.Response(200, json={"folder": folders[fid]})


def test_station_walk_picks_recent_matching_pdfs(tmp_path: Path) -> None:
    c = PoliteClient(cache_root=tmp_path, transport=httpx.MockTransport(fake_fcc), sleep=lambda s: None)
    files = list(fcc.station_files(c, {"id": "1", "service": "tv", "callSign": "WXYZ"}, random.Random(0)))
    assert [f["file_id"] for f in files] == ["f1"]


def test_ucsf_cursor_paging(tmp_path: Path) -> None:
    pages = {"*": ([{"id": "a"}, {"id": "b"}], "c1"), "c1": ([{"id": "c"}], "c2"), "c2": ([], "c2")}

    def solr(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        docs, nxt = pages[req.url.params["cursorMark"]]
        return httpx.Response(200, json={"response": {"docs": docs}, "nextCursorMark": nxt})

    c = PoliteClient(cache_root=tmp_path, transport=httpx.MockTransport(solr), sleep=lambda s: None)
    assert [d["id"] for d in ucsf.search(c, "type:invoice")] == ["a", "b", "c"]
