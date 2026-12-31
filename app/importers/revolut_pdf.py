"""Revolut GBP account statements in PDF."""

import io
import re
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from typing import Any

import pdfplumber

from app.importers.base import (
    Statement,
    StatementError,
    Transaction,
    clean_text,
    parse_amount,
    parse_date,
)

_LINE_TOLERANCE = 3
_COLUMN_TOLERANCE = 3
_POUNDS = re.compile(r"£[\d,]+\.\d{2}")
# "Sep 7, 2026" or "7 Sept 2026", depending on the language chosen in the app.
_DAY = r"(?:[A-Z][a-z]+ \d{1,2}, \d{4}|\d{1,2} [A-Z][a-z]+ \d{4})"
_DATE = re.compile(_DAY)
_PERIOD = re.compile(rf"From {_DAY} to ({_DAY})")
_GENERATED = re.compile(rf"^Generated on the ({_DAY})$", re.M)
_TABLE_HEADER = "Date Description Money out Money in Balance"

Word = dict[str, Any]


@dataclass(frozen=True, slots=True)
class _Columns:
    description: float
    money_out: float
    money_in: float
    balance: float

    def text(self, line: list[Word], start: float, end: float = float("inf")) -> str:
        return " ".join(
            word["text"]
            for word in line
            if start - _COLUMN_TOLERANCE <= word["x0"] < end - _COLUMN_TOLERANCE
        )


class RevolutPdfImporter:
    name = "Revolut PDF"

    def matches(self, data: bytes) -> bool:
        if not data.startswith(b"%PDF"):
            return False
        try:
            with pdfplumber.open(io.BytesIO(data)) as pdf:
                text = pdf.pages[0].extract_text() if pdf.pages else ""
        except Exception:  # pdfplumber raises many unrelated types for damaged files
            return False
        return "Revolut" in text and re.search(r"^[A-Z]{3} Statement$", text, re.M) is not None

    def parse(self, data: bytes) -> list[Statement]:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            first_page = pdf.pages[0].extract_text()
            lines = [line for page in pdf.pages for line in _lines(page.extract_words())]

        if not re.search(r"^GBP Statement$", first_page, re.M):
            raise StatementError("only GBP Revolut statements are supported")
        account = re.search(r"Account Number (\d+)", first_page)
        generated = _GENERATED.search(first_page)
        transactions, closing_balance, last_day = _read(lines)
        if last_day and generated:  # the period may end after the day it was downloaded
            last_day = min(last_day, _date(generated[1]))
        return [
            Statement(
                source=self.name,
                transactions=tuple(transactions),
                account_id=account[1] if account else None,
                currency="GBP",
                closing_balance=closing_balance,
                closing_date=last_day,
            )
        ]


def _lines(words: list[Word]) -> Iterator[list[Word]]:
    line: list[Word] = []
    for word in sorted(words, key=lambda word: word["top"]):
        if line and word["top"] - line[0]["top"] > _LINE_TOLERANCE:
            yield sorted(line, key=lambda word: word["x0"])
            line = []
        line.append(word)
    if line:
        yield sorted(line, key=lambda word: word["x0"])


def _read(lines: list[list[Word]]) -> tuple[list[Transaction], Decimal, date | None]:
    """Read all rows, checking them against the running balance and the printed totals."""
    transactions: list[Transaction] = []
    columns: _Columns | None = None
    balance: Decimal | None = None
    expected_out = expected_in = Decimal(0)
    closing: Decimal | None = None
    last_day: date | None = None
    is_completed = False

    for line in lines:
        text = " ".join(word["text"] for word in line)
        if period := _PERIOD.fullmatch(text):
            last_day = _date(period[1])
        elif text.startswith("Total £"):
            opening, money_out, money_in, closing = _summary(text)
            if balance is not None and opening != balance:
                raise StatementError("a section does not start at the previous balance")
            balance = opening
            expected_out += money_out
            expected_in += money_in
        elif text == _TABLE_HEADER:
            columns = _Columns(*(line[index]["x0"] for index in (1, 2, 4, 6)))
            is_completed = True
        elif text.startswith(("Reverted from ", "Pending from ")):
            is_completed = False  # these payments never left the account
        elif is_completed and columns is not None and balance is not None:
            row = _row(line, columns)
            if row is not None:
                balance += row.amount
                if balance != row.balance:
                    raise StatementError(f"the balance does not add up on {row.date}")
                transactions.append(row)
            elif transactions:
                transactions[-1] = _with_detail(transactions[-1], line, columns)

    if closing is None or columns is None:
        raise StatementError("the statement has no balance summary or no transaction table")
    money_out = -sum((t.amount for t in transactions if t.amount < 0), Decimal(0))
    money_in = sum((t.amount for t in transactions if t.amount > 0), Decimal(0))
    if (money_out, money_in, balance) != (expected_out, expected_in, closing):
        raise StatementError("the transactions do not add up to the statement's totals")
    return transactions, closing, last_day


def _summary(text: str) -> list[Decimal]:
    amounts = [parse_amount(amount) for amount in _POUNDS.findall(text)]
    if len(amounts) != 4:
        raise StatementError("the balance summary is not in the expected format")
    return amounts


def _row(line: list[Word], columns: _Columns) -> Transaction | None:
    day = columns.text(line, 0, columns.description)
    balance = columns.text(line, columns.balance - 15)
    if not _DATE.fullmatch(day) or not _POUNDS.fullmatch(balance):
        return None
    money_out = columns.text(line, columns.money_out, columns.money_in)
    money_in = columns.text(line, columns.money_in, columns.balance - 15)
    if bool(money_out) == bool(money_in):
        raise StatementError(f"cannot tell money in from money out on {day}")
    return Transaction(
        date=_date(day),
        amount=parse_amount(money_in) if money_in else -parse_amount(money_out),
        description=clean_text(columns.text(line, columns.description, columns.money_out)),
        balance=parse_amount(balance),
    )


def _date(text: str) -> date:
    text = re.sub(r"([A-Z][a-z]{2})[a-z]*", r"\1", text)  # "Sept" is "Sep" to Python
    return parse_date(text, "%b %d, %Y" if "," in text else "%d %b %Y")


def _with_detail(row: Transaction, line: list[Word], columns: _Columns) -> Transaction:
    if abs(line[0]["x0"] - columns.description) > _COLUMN_TOLERANCE:
        return row
    text = " ".join(word["text"] for word in line)
    if text.startswith("Revolut Rate "):
        return replace(row, original_amount=columns.text(line, columns.money_out) or None)
    if text.startswith(("To: ", "From: ", "Reference: ")):
        details = f"{row.details}; {text}" if row.details else text
        # Revolut sometimes leaves the description empty and names only the recipient.
        return replace(row, details=details, description=row.description or text.split(": ", 1)[1])
    return row
