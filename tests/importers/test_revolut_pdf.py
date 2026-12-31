from datetime import date
from decimal import Decimal

import pytest
from fpdf import FPDF

from app.importers import StatementError, UnsupportedFileError, read_statements

DATE, DESCRIPTION, MONEY_OUT, MONEY_IN, BALANCE = 43, 125, 335, 417, 520


class Pdf:
    """Draws a made-up statement using Revolut's column positions."""

    def __init__(self) -> None:
        self.pdf = FPDF(unit="pt", format="A4")
        self.page()

    def page(self) -> None:
        self.pdf.add_page()
        self.pdf.set_font("Helvetica", size=8)
        self.y = 40
        self.line((DATE, "GBP Statement"))
        self.line((DATE, "Revolut Example Ltd"))

    def line(self, *cells: tuple[float, str]) -> None:
        self.y += 15
        for x, text in cells:
            self.pdf.text(x, self.y, text)

    def summary(self, opening: str, money_out: str, money_in: str, closing: str) -> None:
        self.line(
            (DATE, "Total"),
            (253, opening),
            (MONEY_OUT, money_out),
            (MONEY_IN, money_in),
            (BALANCE, closing),
        )

    def header(self) -> None:
        self.line(
            (DATE, "Date"),
            (DESCRIPTION, "Description"),
            (MONEY_OUT, "Money out"),
            (MONEY_IN, "Money in"),
            (BALANCE + 6, "Balance"),
        )

    def row(self, day: str, text: str, column: float, amount: str, balance: str) -> None:
        self.line((DATE, day), (DESCRIPTION, text), (column, amount), (BALANCE, balance))

    def data(self) -> bytes:
        return bytes(self.pdf.output())


def statement(money_out: str = "£26.05", second_balance: str = "£1,073.95") -> bytes:
    pdf = Pdf()
    pdf.line((DATE, "Account Number 00000000"))
    pdf.summary("£100.00", money_out, "£1,000.00", "£1,073.95")
    pdf.header()
    pdf.row("Jan 5, 2026", "Noodle Bar", MONEY_OUT, "£6.05", "£93.95")
    pdf.line((DESCRIPTION, "Revolut Rate £1.00 = ¥209"), (MONEY_OUT, "¥1,260"))
    pdf.line((DESCRIPTION, "To: Noodle Bar, Tokyo"))
    pdf.line((DATE, "Report lost or stolen card"))
    pdf.page()
    pdf.header()
    pdf.row("Jan 6, 2026", "Payment from A Friend", MONEY_IN, "£1,000.00", "£1,093.95")
    pdf.line((DESCRIPTION, "Reference: Rent"))
    pdf.line((DESCRIPTION, "From: A Friend"))
    pdf.row("Jan 7, 2026", "", MONEY_OUT, "£20.00", second_balance)
    pdf.line((DESCRIPTION, "To: Example Castle"))
    return pdf.data()


def test_reads_rows_across_pages() -> None:
    [result] = read_statements(statement())

    assert (result.account_id, result.currency) == ("00000000", "GBP")
    assert result.closing_balance == Decimal("1073.95")
    noodles, friend, castle = result.transactions
    assert (noodles.date, noodles.amount) == (date(2026, 1, 5), Decimal("-6.05"))
    assert (noodles.original_amount, noodles.details) == ("¥1,260", "To: Noodle Bar, Tokyo")
    assert (friend.amount, friend.balance) == (Decimal("1000.00"), Decimal("1093.95"))
    assert friend.details == "Reference: Rent; From: A Friend"
    assert castle.description == "Example Castle"


def test_reads_day_first_dates_and_ignores_reverted_payments() -> None:
    pdf = Pdf()
    pdf.line((DATE, "Generated on the 9 Sept 2026"))
    pdf.line((DATE, "From 1 September 2026 to 30 September 2026"))
    pdf.summary("£100.00", "£6.05", "£0.00", "£93.95")
    pdf.header()
    pdf.row("7 Sept 2026", "Noodle Bar", MONEY_OUT, "£6.05", "£93.95")
    pdf.line((DATE, "Reverted from 1 September 2026 to 30 September 2026"))
    pdf.line((DATE, "8 Sept 2026"), (DESCRIPTION, "Taxi"), (MONEY_OUT, "£4.00"))
    pdf.line((DESCRIPTION, "To: Taxi, London"))

    [result] = read_statements(pdf.data())

    [noodles] = result.transactions
    assert (noodles.date, noodles.details) == (date(2026, 9, 7), "")
    assert result.closing_date == date(2026, 9, 9)


def test_rejects_a_balance_that_does_not_add_up() -> None:
    with pytest.raises(StatementError, match="does not add up on 2026-01-07"):
        read_statements(statement(second_balance="£1,000.00"))


def test_rejects_totals_that_do_not_match() -> None:
    with pytest.raises(StatementError, match="statement's totals"):
        read_statements(statement(money_out="£99.00"))


def test_refuses_other_pdfs() -> None:
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica")
    pdf.text(10, 10, "Electricity bill")

    with pytest.raises(UnsupportedFileError):
        read_statements(bytes(pdf.output()))
