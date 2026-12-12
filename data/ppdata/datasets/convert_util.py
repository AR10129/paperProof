"""Small normalisers shared by dataset converters."""

from __future__ import annotations

import re
from datetime import date

from dateutil import parser as dateparser


def digits_amount(raw: str | None) -> str | None:
    """'60,000' / 'Rp 60.000' / '1 234' -> '60000' (currencies written without decimals, e.g. IDR).

    Three digits after the last separator are a thousands group. One or two are decimals that
    some tills print anyway: '9.500,00' is 9500, not 950000.
    """
    if raw is None:
        return None
    neg = raw.strip().startswith("-")
    s = re.sub(r"[^0-9.,]", "", raw)
    m = re.search(r"(?<=\d)[.,](\d{1,2})$", s)
    frac = m[1].rstrip("0") if m else ""
    d = re.sub(r"[.,]", "", s[: m.start()] if m else s)
    if not d:
        return None
    out = f"{int(d)}.{frac}" if frac else str(int(d))
    return f"-{out}" if neg else out


def decimal_amount(raw: str | None) -> str | None:
    """Parse '1,234.56', '1.234,56', '$ 14,625.00', 'RM9.00' into '1234.56'. None if no number."""
    if raw is None:
        return None
    s = re.sub(r"[^0-9.,\-]", "", raw.strip())
    if not re.search(r"\d", s):
        return None
    neg = s.startswith("-")
    s = s.lstrip("-")
    if "-" in s:  # '1931604-1' is an id, not an amount
        return None
    last_dot, last_comma = s.rfind("."), s.rfind(",")
    dec_sep = None
    if last_dot >= 0 and last_comma >= 0:
        dec_sep = "." if last_dot > last_comma else ","
    elif last_dot >= 0 or last_comma >= 0:
        sep = "." if last_dot >= 0 else ","
        tail = s.rsplit(sep, 1)[1]
        if len(tail) in (1, 2) or (s.count(sep) == 1 and len(tail) != 3):
            dec_sep = sep
    if dec_sep:
        whole, frac = s.rsplit(dec_sep, 1)
        whole = re.sub(r"[.,]", "", whole) or "0"
        out = f"{int(whole)}.{frac.ljust(2, '0')}"
    else:
        out = f"{int(re.sub(r'[.,]', '', s))}.00"
    return f"-{out}" if neg and out.strip("0.") else out


def iso_date(raw: str | None, *, dayfirst: bool) -> str | None:
    """Best-effort date -> ISO; None if it doesn't parse to a plausible date."""
    if not raw or not raw.strip():
        return None
    try:
        d = dateparser.parse(raw, dayfirst=dayfirst, fuzzy=True)
    except (ValueError, OverflowError, TypeError):
        return None
    if d is None or not (1950 <= d.year <= date.today().year + 2):
        return None
    return d.date().isoformat()


def underscores(v: str) -> str:
    return v.replace("_", " ").strip()
