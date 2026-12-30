from datetime import date
from decimal import Decimal

import pytest

from app.importers import StatementError, UnsupportedFileError, read_statements

QIF = """!Type:CCard
D27/01/2026
N20260127
T-4.00
PCORNER SHOP     LONDON
M
^
D03/01/2026
N20260103
T1,250.00
PPAYMENT RECEIVED
M
^
"""


def test_reads_qif() -> None:
    [statement] = read_statements(QIF.encode())

    spent, repaid = statement.transactions
    assert (spent.date, spent.amount) == (date(2026, 1, 27), Decimal("-4.00"))
    assert spent.description == "CORNER SHOP LONDON"
    assert (repaid.date, repaid.amount) == (date(2026, 1, 3), Decimal("1250.00"))


def test_amex_csv_spending_becomes_negative() -> None:
    data = (
        b'Date,Description,Amount\n27/01/2026,"CAFE     Watford,",4.84\n03/01/2026,REFUND,-10.00\n'
    )

    [statement] = read_statements(data)

    assert statement.source == "Amex CSV"
    assert [row.amount for row in statement.transactions] == [Decimal("-4.84"), Decimal("10.00")]
    assert statement.transactions[0].description == "CAFE Watford,"


def test_hsbc_csv_keeps_its_signs() -> None:
    data = '\ufeff23/01/2026,Savings,"-5,000.00"\n22/01/2026,Salary CR,"8,000.10"\n'.encode()

    [statement] = read_statements(data)

    assert statement.source == "HSBC CSV"
    assert [row.amount for row in statement.transactions] == [
        Decimal("-5000.00"),
        Decimal("8000.10"),
    ]


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (QIF.replace("27/01/2026", "01/27/2026"), "line 7: not a date"),
        (QIF.replace("T-4.00", "T"), "line 7: not an amount"),
        (QIF.removesuffix("^\n"), "middle of a transaction"),
        ("Date,Description,Amount\n27/01/2026,Cafe,4.84\n28/01/2026,Cafe\n", "line 3: expected 3"),
        ("27/01/2026,Cafe,-4.84\nyesterday,Cafe,-1.00\n", "line 2: not a date"),
    ],
)
def test_a_bad_row_stops_the_import(data: str, message: str) -> None:
    with pytest.raises(StatementError, match=message):
        read_statements(data.encode())


@pytest.mark.parametrize(
    "data", [b"", b"hello", b"a,b,c\n1,2,3\n", b"\xff\x00\x01", b"%PDF-broken"]
)
def test_unknown_files_are_refused(data: bytes) -> None:
    with pytest.raises(UnsupportedFileError):
        read_statements(data)
