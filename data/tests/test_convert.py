from __future__ import annotations

import pytest

from ppdata.datasets import cord, cuad, deepform, funsd, kleister_nda, sroie
from ppdata.datasets.convert_util import decimal_amount, digits_amount, iso_date


@pytest.mark.parametrize(
    ("raw", "want"),
    [
        ("1,234.56", "1234.56"),
        ("1.234,56", "1234.56"),
        ("$ 14,625.00", "14625.00"),
        ("RM9.00", "9.00"),
        ("60,000", "60000.00"),
        ("1,5", "1.50"),
        ("-12.30", "-12.30"),
        ("€ 1 234,5", "1234.50"),
        ("abc", None),
        ("1.234.567", "1234567.00"),
        ("1931604-1", None),
    ],
)
def test_decimal_amount(raw: str, want: str | None) -> None:
    assert decimal_amount(raw) == want


def test_digits_and_dates() -> None:
    assert digits_amount("Rp 60.000") == "60000"
    assert digits_amount("") is None
    # Some tills print decimals even for rupiah.
    assert digits_amount("9.500,00") == "9500"
    assert digits_amount("47619.00") == "47619"
    assert digits_amount("39,200.0") == "39200"
    assert digits_amount("45454.55") == "45454.55"
    assert digits_amount("Rp.0") == "0"
    assert digits_amount("-60.000") == "-60000"
    assert iso_date("25/12/2018", dayfirst=True) == "2018-12-25"
    assert iso_date("02/03/20", dayfirst=False) == "2020-02-03"
    assert iso_date("not a date", dayfirst=True) is None


def test_funsd_kv_pairs() -> None:
    ann = {
        "form": [
            {"id": 1, "text": "Date:", "label": "question", "linking": [[1, 2]]},
            {"id": 2, "text": "3/4/97", "label": "answer", "linking": [[1, 2]]},
            {"id": 3, "text": "To:", "label": "question", "linking": []},
            {"id": 4, "text": "HEADER", "label": "header", "linking": []},
        ]
    }
    assert funsd.kv_pairs(ann) == [{"key": "Date:", "value": "3/4/97"}]


def test_cord_ground_truth() -> None:
    gt = cord.ground_truth(
        {
            "menu": [{"nm": "ICE TEA", "cnt": "2", "price": "20,000"}, {"nm": "RICE", "price": "8.000"}],
            "sub_total": {"subtotal_price": "28,000", "tax_price": "2,800"},
            "total": {"total_price": "30,800"},
        }
    )
    assert gt["total_amount"] == {"amount": "30800", "currency": "IDR"}
    assert gt["line_items"][0] == {
        "description": "ICE TEA",
        "amount": {"amount": "20000", "currency": "IDR"},
        "quantity": "2",
    }
    assert gt["tax_total"]["amount"] == "2800"


def test_sroie_cuad_kleister_deepform() -> None:
    s = sroie.ground_truth(
        {"company": "ABC SDN BHD", "date": "25/12/2018", "address": "1 JALAN", "total": "9.00"}
    )
    assert s == {
        "merchant_name": "ABC SDN BHD",
        "merchant_address": "1 JALAN",
        "date": "2018-12-25",
        "total_amount": {"amount": "9.00", "currency": "MYR"},
    }
    c = cuad.ground_truth(
        [
            {
                "qas": [
                    {
                        "id": "X__Parties",
                        "answers": [{"text": "Acme Inc."}, {"text": "Beta LLC"}, {"text": "Acme Inc."}],
                    },
                    {"id": "X__Governing Law", "answers": [{"text": "laws of Delaware"}]},
                    {"id": "X__Cap On Liability", "answers": []},
                ]
            }
        ]
    )
    assert c["parties"] == ["Acme Inc.", "Beta LLC"] and c["governing_law"] == "laws of Delaware"
    assert "Cap On Liability" not in c["clauses"]
    a = cuad.answers(
        {
            "Parties-Answer": 'Acme Inc. ("Acme"); Beta LLC ("Supplier")',
            "Effective Date-Answer": "",
            "Agreement Date-Answer": "5/22/00",
            "Expiration Date-Answer": "5/22/02",
            "Expiration Date": "['for two years from the Effective Date']",
            "Notice Period To Terminate Renewal- Answer": "6 months",
        }
    )
    assert a == {
        "parties": ["Acme Inc.", "Beta LLC"],
        "effective_date": "2000-05-22",
        "extra": {"expiration_date_computed": "2002-05-22", "renewal_notice_days": 180},
    }
    k = kleister_nda.parse_expected(
        "effective_date=2005-07-21 jurisdiction=New_York party=Foo_Inc party=Bar term=2_years"
    )
    assert k == {
        "effective_date": "2005-07-21",
        "governing_law": "New York",
        "parties": ["Foo Inc", "Bar"],
        "term": "2 years",
    }
    d = deepform.ground_truth(
        {
            "advertiser": "Mike Bloomberg 2020, Inc.",
            "gross_amount": "$1,880.00",
            "contract_num": "507337-1",
            "flight_from": "02/03/20",
            "flight_to": "03/29/20",
        }
    )
    assert d["total_amount"] == {"amount": "1880.00", "currency": "USD"}
    assert d["extra"] == {"contract_num": "507337-1", "flight_from": "2020-02-03", "flight_to": "2020-03-29"}
