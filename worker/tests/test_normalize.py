from __future__ import annotations

from decimal import Decimal

import pytest

from paperproof_worker.normalize import infer_dayfirst, parse_amount, parse_currency, parse_date


@pytest.mark.parametrize(
    ("raw", "want"),
    [
        ("$1,234.56", "1234.56"),
        ("1.234,56 €", "1234.56"),
        ("1 234,56", "1234.56"),
        ("1'234.50 CHF", "1234.50"),
        ("60.000", "60000"),
        ("9.500,00", "9500.00"),
        ("RM9", "9"),
        ("0.5", "0.5"),
        ("(12.00)", "-12.00"),
        ("-$ 45.10", "-45.10"),
        ("45.10-", "-45.10"),
        ("100.00 CR", "-100.00"),
        ("12 Jan 34", None),  # two numbers are not one amount
        ("N/A", None),
        (None, None),
    ],
)
def test_parse_amount(raw: str | None, want: str | None) -> None:
    assert parse_amount(raw) == (Decimal(want) if want else None)


@pytest.mark.parametrize(
    ("raw", "dayfirst", "want"),
    [
        ("2024-05-13", None, ("2024-05-13", False)),
        ("13/05/2024", None, ("2024-05-13", False)),
        ("05/13/24", None, ("2024-05-13", False)),
        ("03/04/2025", None, ("2025-03-04", True)),
        ("03/04/2025", True, ("2025-04-03", False)),
        ("04/04/2025", None, ("2025-04-04", False)),
        ("May 13, 2024", None, ("2024-05-13", False)),
        ("13 mai 2024", None, ("2024-05-13", False)),
        ("13. März 2024", None, ("2024-03-13", False)),
        ("7th day of September, 1999", None, ("1999-09-07", False)),
        ("31/02/2024", None, (None, False)),
        ("no date", None, (None, False)),
    ],
)
def test_parse_date(raw: str, dayfirst: bool | None, want: tuple[str | None, bool]) -> None:
    assert parse_date(raw, dayfirst) == want


def test_dayfirst_comes_from_the_document() -> None:
    assert infer_dayfirst("issued 03/04/2025, due 25/04/2025") is True
    assert infer_dayfirst("03/04/2025 and 04/25/2025") is False
    assert infer_dayfirst("03/04/2025 TOTAL RM 9.00") is True
    assert infer_dayfirst("Austin, TX 78701") is False
    assert infer_dayfirst("03/04/2025") is None


def test_currency() -> None:
    assert parse_currency("12 EUR") == "EUR"
    assert parse_currency("£5") == "GBP"
    assert parse_currency("$5") is None  # many dollars
    assert parse_currency("CA$ 5") == "CAD"  # not "A$"
    assert parse_currency("SUBTOTAL FORM 5") is None  # not "RM", nor any code inside a word


def test_separators_misread_by_ocr() -> None:
    assert parse_amount("$1.812.33") == Decimal("1812.33")
    assert parse_amount("4.917.450") == Decimal("4917450")
    assert parse_date("January 22.2026") == ("2026-01-22", False)


def test_australian_dollars_mean_day_first() -> None:
    assert infer_dayfirst("05/01/2026 A$ 2,112.95") is True
    assert infer_dayfirst("05/01/2026 CA$ 2,112.95") is None
