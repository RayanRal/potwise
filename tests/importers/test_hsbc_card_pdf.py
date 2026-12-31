from datetime import date
from decimal import Decimal

import pytest
from fpdf import FPDF

from app.importers import StatementError, read_statements


def statement(
    debits: str = "1,015.50", row: str = "02 Sep21 01 Sep21 )))CAFE LONDON 15.50"
) -> bytes:
    lines = [
        "Your Visa Card statement",
        "www.hsbc.co.uk",
        "PreviousBalance 20.00",
        f"Debits {debits}",
        "Credits 20.00",
        "New Balance 1,015.50",
        "Statement Date 13 September 2021 Cardnumber Sheet number1 of1",
        "0000 1111 2222 3333",
        "20 Aug 21 19 Aug 21 PAYMENT - THANK YOU 20.00CR",
        row,
        "03 Sep21 02 Sep21 SOFA SHOP 1,000.00",
        "Summary Of Interest On This Statement",
    ]
    pdf = FPDF(unit="pt")
    pdf.add_page()
    pdf.set_font("Helvetica", size=8)
    for number, line in enumerate(lines, start=1):
        pdf.text(40, 40 + 15 * number, line)
    return bytes(pdf.output())


def test_reads_purchases_payments_and_what_is_owed() -> None:
    [result] = read_statements(statement())

    payment, cafe, sofa = result.transactions
    assert (payment.date, payment.amount) == (date(2021, 8, 19), Decimal("20.00"))
    assert (cafe.date, cafe.amount) == (date(2021, 9, 1), Decimal("-15.50"))
    assert cafe.description == "CAFE LONDON"
    assert sofa.amount == Decimal("-1000.00")
    assert result.account_id == "0000-1111-2222-3333"
    assert (result.closing_balance, result.closing_date) == (Decimal("-1015.50"), date(2021, 9, 13))


def test_rejects_totals_that_do_not_match() -> None:
    with pytest.raises(StatementError, match="statement's totals"):
        read_statements(statement(debits="1,000.00"))


def test_rejects_a_row_it_cannot_read() -> None:
    with pytest.raises(StatementError, match="cannot read the row"):
        read_statements(statement(row="02 Sep21 01 Sep21 CAFE LONDON"))
