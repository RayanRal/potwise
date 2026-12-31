from datetime import date
from decimal import Decimal

import pytest

from app.importers import StatementError, read_statements

HEADER = "OFXHEADER:100\r\nDATA:OFXSGML\r\nVERSION:102\r\nCHARSET:1252\r\n\r\n"
CARD = """<OFX><CREDITCARDMSGSRSV1><CCSTMTTRNRS><CCSTMTRS>
<CURDEF>GBP</CURDEF><CCACCTFROM><ACCTID>0000</ACCTID></CCACCTFROM><BANKTRANLIST>
<STMTTRN><TRNTYPE>DEBIT</TRNTYPE><DTPOSTED>20260105000000</DTPOSTED><TRNAMT>-12.50</TRNAMT>
<FITID>A1</FITID><NAME>BEAN &amp; LEAF      LONDON</NAME><MEMO></MEMO></STMTTRN>
<STMTTRN><TRNTYPE>DEBIT</TRNTYPE><DTPOSTED>20260104000000</DTPOSTED><TRNAMT>-0.37</TRNAMT>
<FITID>A1</FITID><NAME>FOREIGN FEE</NAME><MEMO>JPY 2500</MEMO></STMTTRN>
<DTEND>20260105000000</DTEND></BANKTRANLIST>
<LEDGERBAL><BALAMT>12.87</BALAMT><DTASOF>20260108</DTASOF></LEDGERBAL></CCSTMTRS></CCSTMTTRNRS>
</CREDITCARDMSGSRSV1></OFX>"""


def test_reads_a_card_statement_and_keeps_rows_that_share_a_bank_id() -> None:
    [statement] = read_statements((HEADER + CARD).encode())

    assert (statement.account_id, statement.currency) == ("0000", "GBP")
    assert statement.closing_balance == Decimal("-12.87")  # owed
    assert statement.closing_date == date(2026, 1, 8)
    first, second = statement.transactions
    assert first.date == date(2026, 1, 5)
    assert first.amount == Decimal("-12.50")
    assert first.description == "BEAN & LEAF LONDON"
    assert second.details == "JPY 2500"
    assert first.bank_id == second.bank_id == "A1"


def test_reads_values_without_closing_tags() -> None:
    body = (
        "<OFX><STMTRS><CURDEF>GBP\n<STMTTRN>\n<DTPOSTED>20260105\n<TRNAMT>100.00\n"
        "<NAME>Example Employer\n</STMTTRN></STMTRS></OFX>"
    )

    [statement] = read_statements((HEADER + body).encode())

    assert statement.transactions[0].amount == Decimal("100.00")
    assert statement.transactions[0].description == "Example Employer"


def test_past_balance_belongs_to_the_end_of_the_period() -> None:
    body = (
        "<OFX><STMTRS><DTEND>20251231<LEDGERBAL><BALAMT>50.00<DTASOF>20260108</LEDGERBAL>"
        "</STMTRS></OFX>"
    )

    [statement] = read_statements((HEADER + body).encode())

    assert statement.closing_balance == Decimal("50.00")
    assert statement.closing_date == date(2025, 12, 31)


@pytest.mark.parametrize(
    "body",
    [
        CARD[: CARD.index("</BANKTRANLIST>")],
        CARD.replace("<TRNAMT>-0.37</TRNAMT>", ""),
        CARD.replace("-0.37", "unknown"),
        "<OFX></OFX>",
    ],
    ids=["cut off", "no amount", "bad amount", "no statement"],
)
def test_rejects_incomplete_files(body: str) -> None:
    with pytest.raises(StatementError):
        read_statements((HEADER + body).encode())
