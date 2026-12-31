"""HSBC UK credit card statements in PDF."""

import io
import re
from decimal import Decimal

import pdfplumber

from app.importers.base import (
    Statement,
    StatementError,
    Transaction,
    clean_text,
    parse_amount,
    parse_date,
)

_TITLE = "Your Visa Card statement"
_AMOUNT = r"[\d,]+\.\d{2}"
# The day it reached the account, the day it was made, what it was, and the amount.
_DAY = r"\d{2} [A-Z][a-z]{2} ?\d{2}"
_ROW = re.compile(rf"{_DAY} (?P<day>{_DAY}) (?P<text>.+?) (?P<amount>{_AMOUNT})(?P<credit>CR)?")
_STARTS_LIKE_ROW = re.compile(rf"{_DAY} {_DAY} ")
_NUMBER = re.compile(r"\b(\d{4}) (\d{4}) (\d{4}) (\d{4})\b")
_STATEMENT_DATE = re.compile(r"Statement Date (\d{1,2} [A-Z][a-z]+ \d{4})")
_CONTACTLESS = ")))"


class HsbcCardPdfImporter:
    name = "HSBC card PDF"

    def matches(self, data: bytes) -> bool:
        if not data.startswith(b"%PDF"):
            return False
        try:
            with pdfplumber.open(io.BytesIO(data)) as pdf:
                text = pdf.pages[0].extract_text() if pdf.pages else ""
        except Exception:  # pdfplumber raises many unrelated types for damaged files
            return False
        return _TITLE in text and "hsbc.co.uk" in text

    def parse(self, data: bytes) -> list[Statement]:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            text = "\n".join(page.extract_text() for page in pdf.pages)

        number, day = _NUMBER.search(text), _STATEMENT_DATE.search(text)
        if number is None or day is None:
            raise StatementError("the statement has no card number or no date")
        transactions = _rows(text)
        opening, debits, credits, closing = (
            _summary(text, name)
            for name in ("Previous ?Balance", "Debits", "Credits", "New ?Balance")
        )
        money_out = -sum((row.amount for row in transactions if row.amount < 0), Decimal(0))
        money_in = sum((row.amount for row in transactions if row.amount > 0), Decimal(0))
        if (money_out, money_in) != (debits, credits) or opening + debits - credits != closing:
            raise StatementError("the transactions do not add up to the statement's totals")
        return [
            Statement(
                source=self.name,
                transactions=tuple(transactions),
                account_id="-".join(number.groups()),  # as in HSBC's OFX files
                currency="GBP",
                closing_balance=-closing,
                closing_date=parse_date(day[1], "%d %B %Y"),
            )
        ]


def _rows(text: str) -> list[Transaction]:
    rows = []
    for line in text.splitlines():
        if row := _ROW.fullmatch(line):
            amount = parse_amount(row["amount"])
            rows.append(
                Transaction(
                    date=parse_date(row["day"].replace(" ", ""), "%d%b%y"),
                    amount=amount if row["credit"] else -amount,
                    description=clean_text(row["text"].removeprefix(_CONTACTLESS)),
                )
            )
        elif _STARTS_LIKE_ROW.match(line):
            raise StatementError(f"cannot read the row {line!r}")
    return rows


def _summary(text: str, name: str) -> Decimal:
    found = re.search(rf"^{name} ({_AMOUNT})(CR)?$", text, re.M)
    if found is None:
        raise StatementError("the account summary is not in the expected format")
    return -parse_amount(found[1]) if found[2] else parse_amount(found[1])
