"""`ppdata` command line (ADR-0020)."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Sequence
from typing import Any

from ppdata import cases, paths, splits


def cmd_download(a: argparse.Namespace) -> int:
    from ppdata.datasets.common import load_manifest
    from ppdata.datasets.registry import DATASETS, MANUAL
    from ppdata.http import PoliteClient

    names = list(DATASETS) if a.names == ["all"] else a.names
    manifest = load_manifest()
    with PoliteClient() as client:
        for n in names:
            if n in MANUAL:
                print(f"{n}: manual — {MANUAL[n]}")
                continue
            DATASETS[n].download(client, manifest)
            print(f"{n}: downloaded")
    return 0


def cmd_convert(a: argparse.Namespace) -> int:
    from ppdata.datasets.registry import DATASETS

    names = list(DATASETS) if a.names == ["all"] else a.names
    for n in names:
        # Converters do not know the splits: a test document must never be written as `dev`.
        n_written = cases.write_jsonl(
            paths.cases_dir() / f"{n}.jsonl", splits.with_known_splits(DATASETS[n].convert())
        )
        print(f"{n}: {n_written} cases")
    return 0


def cmd_synth(a: argparse.Namespace) -> int:
    from ppdata.synth.generate import SOURCE, generate

    n = cases.write_jsonl(
        paths.cases_dir() / f"{SOURCE}.jsonl", generate(a.n_per_layout, a.seed, a.layouts or None)
    )
    print(f"synthetic: {n} cases")
    return 0


def cmd_splits(a: argparse.Namespace) -> int:
    if a.action == "build":
        old = splits.load_manifest()
        all_cases = list(cases.all_cases())
        manifest, updated = splits.build(all_cases, old)
        problems = splits.check(old, manifest)
        if problems:
            print("\n".join(problems), file=sys.stderr)
            return 1
        splits.write_manifest(manifest)
        by_source: dict[str, list[cases.EvalCase]] = {}
        for c in updated:
            by_source.setdefault(c.source, []).append(c)
        for src, cs in by_source.items():
            cases.write_jsonl(paths.cases_dir() / f"{src}.jsonl", cs)
        print(json.dumps(splits.summary(manifest), indent=1))
        return 0
    # check: the working manifest against the committed one, and cases against the manifest
    rel = splits.manifest_path().relative_to(paths.repo_root()).as_posix()
    try:
        old = base_manifest(a.base, rel)
    except RuntimeError as e:
        print(f"splits check: {e}", file=sys.stderr)
        return 2
    new = splits.load_manifest()
    problems = splits.check(old, new)
    docs = new.get("docs", {})
    for c in cases.all_cases():
        d = docs.get(c.doc_id)
        if d is None:
            problems.append(f"{c.doc_id}: not in the splits manifest (run `ppdata splits build`)")
        elif d["split"] != c.split:
            problems.append(f"{c.doc_id}: case says {c.split}, manifest says {d['split']}")
    if problems:
        print("\n".join(problems[:200]), file=sys.stderr)
        return 1
    print(f"splits ok ({len(docs)} docs)")
    return 0


def base_manifest(base: str, rel: str) -> dict[str, Any]:
    """The splits manifest committed at `base`; empty only if it did not exist there yet.

    Any other git failure (unknown or unreachable revision, all-zero push SHA, shallow
    clone) is an error: comparing against an empty manifest would accept every move.
    """
    root = str(paths.repo_root())

    def git(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["git", "-C", root, *args], capture_output=True, text=True)

    if git("rev-parse", "--verify", "--quiet", f"{base}^{{commit}}").returncode != 0:
        raise RuntimeError(f"cannot resolve base revision {base!r}; refusing to compare against nothing")
    if git("cat-file", "-e", f"{base}:{rel}").returncode != 0:
        return {"docs": {}}  # the manifest was first committed after `base`
    shown = git("show", f"{base}:{rel}")
    if shown.returncode != 0:
        raise RuntimeError(f"cannot read {rel} at {base}: {shown.stderr.strip()}")
    old: dict[str, Any] = json.loads(shown.stdout)
    return old


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ppdata", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("download", help="download public datasets (checksummed)")
    d.add_argument("names", nargs="+", help="dataset names or 'all'")
    d.set_defaults(fn=cmd_download)

    c = sub.add_parser("convert", help="convert downloaded datasets to eval cases")
    c.add_argument("names", nargs="+")
    c.set_defaults(fn=cmd_convert)

    s = sub.add_parser("synth", help="generate synthetic documents (needs WeasyPrint)")
    s.add_argument("--n-per-layout", type=int, default=30)
    s.add_argument("--seed", type=int, default=20261207)
    s.add_argument("--layouts", nargs="*")
    s.set_defaults(fn=cmd_synth)

    sp = sub.add_parser("splits", help="assign / check fixed splits")
    sp.add_argument("action", choices=["build", "check"])
    sp.add_argument("--base", default="HEAD", help="git revision holding the committed manifest (check)")
    sp.set_defaults(fn=cmd_splits)

    from ppdata.cli_holdout import register

    register(sub)
    return p


def main(argv: Sequence[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)  # progress lines reach redirected logs promptly
    args = build_parser().parse_args(argv)
    rc: int = args.fn(args)
    return rc


if __name__ == "__main__":
    sys.exit(main())
