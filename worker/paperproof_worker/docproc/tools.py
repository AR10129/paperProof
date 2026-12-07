"""External tools (qpdf, LibreOffice, Tesseract) behind small, tested wrappers.

Every call has a timeout, no shell, and fixed argv; file paths are ours (scratch
dir), never names taken from the upload.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from functools import cache
from pathlib import Path


class ToolError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(code, message)  # picklable across the isolation boundary
        self.code = code
        self.message = message

    def __str__(self) -> str:
        return self.message


@dataclass(frozen=True)
class Result:
    returncode: int
    stdout: str
    stderr: str


def run(argv: list[str], *, timeout_s: float, cwd: Path | None = None) -> Result:
    exe = shutil.which(argv[0])
    if exe is None:
        raise ToolError("tool_missing", f"{argv[0]} is not installed")
    with (
        subprocess.Popen(  # noqa: S603 - fixed argv, no shell
            [exe, *argv[1:]], stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=cwd
        ) as p
    ):
        try:
            out, err = p.communicate(timeout=timeout_s)
        except subprocess.TimeoutExpired as e:
            # soffice is a launcher: killing only p would orphan soffice.bin.
            _kill_tree(p.pid)
            p.kill()
            p.communicate()
            raise ToolError("tool_timeout", f"{argv[0]} timed out after {timeout_s:.0f}s") from e
    return Result(p.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace"))


def _descendants(pid: int) -> list[int]:
    """All descendant pids of `pid` (Linux /proc; empty elsewhere)."""
    children: dict[int, list[int]] = {}
    proc = Path("/proc")
    if sys.platform != "linux" or not proc.is_dir():
        return []
    for d in proc.iterdir():
        if not d.name.isdigit():
            continue
        try:
            stat = (d / "stat").read_text()
        except OSError:
            continue
        # pid (comm) state ppid ...; comm may contain spaces/parens: split after the last ')'
        fields = stat[stat.rfind(")") + 2 :].split()
        if len(fields) > 1:
            children.setdefault(int(fields[1]), []).append(int(d.name))
    out: list[int] = []
    stack = [pid]
    while stack:
        for c in children.get(stack.pop(), []):
            out.append(c)
            stack.append(c)
    return out


def _kill_tree(pid: int) -> None:
    if sys.platform == "win32":
        return
    for d in reversed(_descendants(pid)):
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.kill(d, signal.SIGKILL)


# ---------------------------------------------------------------------- qpdf
# Exit codes: 0 ok, 2 errors, 3 warnings. --requires-password: 0 yes, 2 not
# encrypted, 3 encrypted without a user password (opens fine, may be restricted).


@dataclass(frozen=True)
class PdfCheck:
    encrypted: bool
    needs_password: bool
    ok: bool  # readable (exit 0 or 3)
    clean: bool  # no warnings either (exit 0): a 3 means qpdf had to recover something
    detail: str


def qpdf_check(pdf: Path, timeout_s: float = 60) -> PdfCheck:
    pw = run(["qpdf", "--requires-password", str(pdf)], timeout_s=timeout_s)
    if pw.returncode == 0:
        return PdfCheck(
            encrypted=True, needs_password=True, ok=False, clean=False, detail="password required"
        )
    encrypted = pw.returncode == 3
    chk = run(["qpdf", "--check", str(pdf)], timeout_s=timeout_s)
    detail = (chk.stderr or chk.stdout).strip().splitlines()
    return PdfCheck(
        encrypted=encrypted,
        needs_password=False,
        ok=chk.returncode in (0, 3),
        clean=chk.returncode == 0,
        detail=" | ".join(detail[-3:])[:500],
    )


def qpdf_rewrite(src: Path, dst: Path, *, decrypt: bool, timeout_s: float = 120) -> bool:
    """Rewrite (repairs most xref/stream damage; drops owner-password restrictions)."""
    argv = ["qpdf", "--object-streams=preserve"]
    if decrypt:
        argv.append("--decrypt")
    r = run([*argv, str(src), str(dst)], timeout_s=timeout_s)
    return r.returncode in (0, 3) and dst.exists() and dst.stat().st_size > 0


@cache
def qpdf_version() -> str:
    try:
        return run(["qpdf", "--version"], timeout_s=10).stdout.splitlines()[0].strip()
    except (ToolError, IndexError):
        return "unknown"


# ---------------------------------------------------------------- LibreOffice


def docx_to_pdf(docx: Path, out_dir: Path, timeout_s: float = 60) -> Path:
    """Headless LibreOffice with a throwaway profile (no shared state between jobs)."""
    with tempfile.TemporaryDirectory(prefix="lo-profile-", dir=out_dir) as profile:
        r = run(
            [
                "soffice",
                f"-env:UserInstallation=file://{Path(profile).as_posix()}",
                "--headless",
                "--norestore",
                "--nolockcheck",
                "--convert-to",
                "pdf",
                "--outdir",
                str(out_dir),
                str(docx),
            ],
            timeout_s=timeout_s,
        )
    out = out_dir / (docx.stem + ".pdf")
    if r.returncode != 0 or not out.exists() or out.stat().st_size == 0:
        raise ToolError("docx_conversion_failed", (r.stderr or r.stdout).strip()[:500] or "no output")
    return out


# ------------------------------------------------------------------ Tesseract


@cache
def tesseract_version() -> str:
    try:
        r = run(["tesseract", "--version"], timeout_s=10)
        return (r.stdout or r.stderr).splitlines()[0].strip()
    except (ToolError, IndexError):
        return "unknown"
