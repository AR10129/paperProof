"""Cross-field rules for invoices and receipts. Every rule compares amounts as Decimal."""

from __future__ import annotations

from collections.abc import Iterable
from decimal import Decimal


def tolerance(total: Decimal, lines: int = 1) -> Decimal:
    """ADR-0011: rounding differences grow with the number of lines, but never past one unit."""
    return min(Decimal(1), max(Decimal("0.01") * max(1, lines), abs(total) * Decimal("0.005")))


def lines_match_subtotal(
    amounts: Iterable[Decimal], subtotal: Decimal | None, total: Decimal | None, tax: Decimal | None
) -> tuple[bool, Decimal, Decimal] | None:
    """(ok, sum, expected) or None if there is nothing to compare.

    Prices may include tax, so lines that add up to the total are right too.
    """
    rows = list(amounts)
    if not rows or (subtotal is None and total is None):
        return None
    s = sum(rows, Decimal(0))
    targets = [t for t in (subtotal, total, total - tax if total is not None and tax is not None else None)]
    known = [t for t in targets if t is not None]
    expected = known[0]
    return any(abs(s - t) <= tolerance(t, len(rows)) for t in known), s, expected


def total_adds_up(
    subtotal: Decimal | None, tax: Decimal | None, total: Decimal | None
) -> tuple[bool, Decimal] | None:
    """(ok, expected total). Tax may already be inside the subtotal."""
    if subtotal is None or tax is None or total is None:
        return None
    t = tolerance(total)
    return abs(subtotal + tax - total) <= t or abs(subtotal - total) <= t, subtotal + tax
