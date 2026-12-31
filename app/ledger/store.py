"""Accounts, and saving statements without duplicates."""

import hashlib
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum

from app.database import PotwiseError, atomic
from app.importers import Statement, Transaction

_SIMILAR_DAYS = 5

Key = tuple[date, int, str]


class Similar(Enum):
    """What to do with rows that another file format already gave with a slightly other date."""

    STOP = "stop"
    SKIP = "skip"
    KEEP = "keep"


class SimilarTransactionsError(PotwiseError):
    pass


class UnknownAccountError(PotwiseError):
    pass


class NewNumberError(PotwiseError):
    pass


@dataclass(frozen=True, slots=True)
class ImportResult:
    account: str
    added: int
    duplicates: int
    similar_skipped: int


def add_account(connection: sqlite3.Connection, name: str, currency: str = "GBP") -> None:
    name = name.strip()
    if not name:
        raise PotwiseError("an account needs a name")
    try:
        connection.execute("INSERT INTO accounts (name, currency) VALUES (?, ?)", (name, currency))
    except sqlite3.IntegrityError as error:
        raise PotwiseError(f"there is already an account called {name!r}") from error


def import_statements(
    connection: sqlite3.Connection,
    statements: Sequence[Statement],
    file_name: str,
    account: str | None = None,
    similar: Similar = Similar.STOP,
    new_number: bool = False,
) -> list[ImportResult]:
    """Save one file's statements. If any part fails, none of the file is saved."""
    with atomic(connection):
        return [
            _import(connection, statement, file_name, account, similar, new_number)
            for statement in statements
        ]


def _import(
    connection: sqlite3.Connection,
    statement: Statement,
    file_name: str,
    account_name: str | None,
    similar: Similar,
    new_number: bool,
) -> ImportResult:
    account = _find_account(connection, statement, account_name, new_number)
    if statement.currency and statement.currency != account["currency"]:
        raise PotwiseError(
            f"the statement is in {statement.currency} but {account['name']} "
            f"is in {account['currency']}"
        )

    new, unmatched = _without_duplicates(connection, account["id"], statement)
    duplicates = len(statement.transactions) - len(new)
    lookalikes = _match_loosely(new, unmatched, _SIMILAR_DAYS)
    skipped = 0
    if lookalikes and similar is Similar.STOP:
        raise SimilarTransactionsError(
            f"{len(lookalikes)} transactions look like ones already imported into "
            f"{account['name']} from another format, with dates up to {_SIMILAR_DAYS} days apart"
        )
    if similar is Similar.SKIP:
        skipped = len(lookalikes)
        new = [row for index, row in enumerate(new) if index not in lookalikes]

    if new:
        _save(connection, account["id"], statement.source, file_name, new)
    if statement.closing_balance is not None and statement.closing_date is not None:
        connection.execute(
            "UPDATE accounts SET balance_minor = ?, balance_date = ? "
            "WHERE id = ? AND coalesce(balance_date, '') <= ?",
            (
                _minor(statement.closing_balance),
                str(statement.closing_date),
                account["id"],
                str(statement.closing_date),
            ),
        )
    return ImportResult(account["name"], len(new), duplicates, skipped)


def account_of(connection: sqlite3.Connection, statement: Statement) -> sqlite3.Row | None:
    """The account that earlier files with this account number went to."""
    row: sqlite3.Row | None = connection.execute(
        "SELECT a.* FROM accounts a JOIN account_numbers n ON n.account_id = a.id "
        "WHERE n.fingerprint = ?",
        (_fingerprint(statement),),
    ).fetchone()
    return row


def _fingerprint(statement: Statement) -> str | None:
    # Only a fingerprint is stored: for cards the statement gives the full card number.
    number = statement.account_id
    return hashlib.sha256(number.encode()).hexdigest() if number else None


def _find_account(
    connection: sqlite3.Connection, statement: Statement, name: str | None, new_number: bool
) -> sqlite3.Row:
    fingerprint = _fingerprint(statement)
    known = account_of(connection, statement)

    if name is None:
        if known is None:
            raise UnknownAccountError(
                "cannot tell which account this file belongs to; name the account"
            )
        return known

    account = connection.execute("SELECT * FROM accounts WHERE name = ?", (name,)).fetchone()
    if account is None:
        raise PotwiseError(f"there is no account called {name!r}")
    if known is not None and known["id"] != account["id"]:
        raise PotwiseError(f"this file belongs to {known['name']}, not {account['name']}")
    if fingerprint and known is None:
        has_number = connection.execute(
            "SELECT 1 FROM account_numbers WHERE account_id = ?", (account["id"],)
        ).fetchone()
        if has_number and not new_number:
            raise NewNumberError(
                f"this file has a different account number from earlier files for {account['name']}"
            )
        connection.execute(
            "INSERT INTO account_numbers VALUES (?, ?)", (fingerprint, account["id"])
        )
    return account


def _without_duplicates(
    connection: sqlite3.Connection, account_id: int, statement: Statement
) -> tuple[list[Transaction], list[Transaction]]:
    """Return the rows not saved yet, and the saved rows from other formats left unmatched.

    Rows are counted rather than compared one by one: two identical coffees on one day are
    both kept, and importing them again adds nothing. Bank IDs are not used, because banks
    reuse them and only some formats have them.
    """
    saved: dict[Key, list[tuple[Transaction, str]]] = {}
    for row in connection.execute(
        "SELECT t.date, t.amount_minor, t.description, t.details, i.source "
        "FROM transactions t JOIN imports i ON i.id = t.import_id WHERE t.account_id = ?",
        (account_id,),
    ):
        transaction = Transaction(
            date=date.fromisoformat(row["date"]),
            amount=Decimal(row["amount_minor"]) / 100,
            description=row["description"],
            details=row["details"],
        )
        saved.setdefault(_key(transaction), []).append((transaction, row["source"]))

    new = []
    for transaction in statement.transactions:
        if same := saved.get(_key(transaction)):
            same.pop()
        else:
            new.append(transaction)

    other_formats = [
        transaction
        for rows in saved.values()
        for transaction, source in rows
        if source != statement.source
    ]
    matched = _match_loosely(new, other_formats, max_days=0)
    return [row for index, row in enumerate(new) if index not in matched], other_formats


def _match_loosely(
    new: list[Transaction], other_formats: list[Transaction], max_days: int
) -> set[int]:
    """Find new rows that another format already gave, using up each saved row once.

    Formats word the same row differently: one may leave out the details, or join them on.
    """
    by_amount: dict[int, list[Transaction]] = {}
    for row in other_formats:
        by_amount.setdefault(_minor(row.amount), []).append(row)

    found = set()
    for index, transaction in enumerate(new):
        texts = _texts(transaction)
        fits = [
            row
            for row in by_amount.get(_minor(transaction.amount), [])
            if abs(row.date - transaction.date).days <= max_days and texts & _texts(row)
        ]
        if fits:
            nearest = min(fits, key=lambda row: abs(row.date - transaction.date))
            by_amount[_minor(transaction.amount)].remove(nearest)
            other_formats.remove(nearest)
            found.add(index)
    return found


def _save(
    connection: sqlite3.Connection,
    account_id: int,
    source: str,
    file_name: str,
    transactions: list[Transaction],
) -> None:
    import_id = connection.execute(
        "INSERT INTO imports (account_id, source, file_name) VALUES (?, ?, ?)",
        (account_id, source, file_name),
    ).lastrowid
    connection.executemany(
        "INSERT INTO transactions (account_id, import_id, date, amount_minor, description, "
        "details, bank_id, balance_minor, original_amount) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                account_id,
                import_id,
                row.date.isoformat(),
                _minor(row.amount),
                row.description,
                row.details,
                row.bank_id,
                None if row.balance is None else _minor(row.balance),
                row.original_amount,
            )
            for row in transactions
        ],
    )


def _key(transaction: Transaction) -> Key:
    return (
        transaction.date,
        _minor(transaction.amount),
        _text(transaction.description, transaction.details),
    )


def _text(description: str, details: str) -> str:
    # OFX splits the text in two where CSV has it in one piece.
    return f"{description} {details}".strip()


def _texts(transaction: Transaction) -> set[str]:
    return {
        transaction.description,
        _text(transaction.description, transaction.details),
    } - {""}


def _minor(amount: Decimal) -> int:
    minor = amount * 100
    if minor != int(minor):
        raise PotwiseError(f"{amount} has more than two decimal places")
    return int(minor)
