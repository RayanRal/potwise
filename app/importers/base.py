"""What every importer produces, plus helpers they share."""

import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Protocol


class StatementError(ValueError):
    """The file could not be read completely and reliably."""


class UnsupportedFileError(StatementError):
    """No importer recognises the file."""


@dataclass(frozen=True, slots=True)
class Transaction:
    date: date
    amount: Decimal
    """Negative when money leaves the account, positive when it arrives."""
    description: str
    details: str = ""
    bank_id: str | None = None
    """The bank's own ID. Not always unique: HSBC sometimes reuses one."""
    balance: Decimal | None = None
    """Account balance after this transaction, when the statement shows it."""
    original_amount: str | None = None
    """Foreign-currency amount exactly as printed, e.g. "¥1,260"."""


@dataclass(frozen=True, slots=True)
class Statement:
    source: str
    transactions: tuple[Transaction, ...]
    account_id: str | None = None
    currency: str | None = None
    closing_balance: Decimal | None = None
    """What is in the account; below zero when money is owed."""
    closing_date: date | None = None


class Importer(Protocol):
    @property
    def name(self) -> str: ...

    def matches(self, data: bytes) -> bool:
        """Say whether this importer understands the file, judging by its content."""
        ...

    def parse(self, data: bytes) -> list[Statement]:
        """Read every transaction, or raise StatementError. Never skip a bad row."""
        ...


_NUMBER = re.compile(r"[+-]?\d[\d,]*(\.\d+)?")


def parse_amount(text: str) -> Decimal:
    cleaned = text.strip().replace("£", "")
    if not _NUMBER.fullmatch(cleaned):
        raise StatementError(f"not an amount: {text!r}")
    return Decimal(cleaned.replace(",", ""))


def parse_date(text: str, date_format: str) -> date:
    try:
        return datetime.strptime(text.strip(), date_format).date()
    except ValueError as error:
        raise StatementError(f"not a date in the expected format: {text!r}") from error


def clean_text(text: str) -> str:
    return " ".join(text.split())


def decode(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")
