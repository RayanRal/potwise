"""Pairing the two sides of a payment between the user's own accounts."""

import re
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date

from app.ledger.database import LedgerError, atomic

_DAYS_BEFORE = 1
_DAYS_AFTER = 3

# How statements word money arriving from an account rather than, say, a refund from a shop.
_ARRIVING_TRANSFER = re.compile(r"(payment|transfer)\b", re.IGNORECASE)

_PAIR_COLUMNS = """
    o.id AS out_id, i.id AS in_id, o.date AS out_date, i.date AS in_date,
    i.amount_minor AS amount_minor, oa.currency AS currency,
    oa.name AS out_account, ia.name AS in_account,
    o.description AS out_description, i.description AS in_description
"""
_PAIR_ACCOUNTS = """
    JOIN accounts oa ON oa.id = o.account_id JOIN accounts ia ON ia.id = i.account_id
"""


@dataclass(frozen=True, slots=True)
class Transfer:
    out_id: int
    in_id: int
    out_date: date
    in_date: date
    amount_minor: int
    currency: str
    out_account: str
    in_account: str
    out_description: str
    in_description: str


def pair_transfers(connection: sqlite3.Connection) -> int:
    """Pair payments that are clearly transfers. Returns how many were paired."""
    with atomic(connection):
        clear = [c for c in _candidates(connection) if _ARRIVING_TRANSFER.match(c.in_description)]
        pairs = _one_to_one(clear)
        connection.executemany(
            "INSERT INTO transfers (out_id, in_id) VALUES (?, ?)",
            [(pair.out_id, pair.in_id) for pair in pairs],
        )
    return len(pairs)


def paired_transfers(connection: sqlite3.Connection) -> list[Transfer]:
    query = (
        f"SELECT {_PAIR_COLUMNS} FROM transfers t "  # noqa: S608 - constants only
        "JOIN transactions o ON o.id = t.out_id JOIN transactions i ON i.id = t.in_id "
        f"{_PAIR_ACCOUNTS} ORDER BY o.date, o.id"
    )
    return [_transfer(row) for row in connection.execute(query)]


def possible_transfers(connection: sqlite3.Connection) -> list[Transfer]:
    """Unpaired payments whose amounts and dates fit, for the user to judge."""
    return list(_candidates(connection))


def pair(connection: sqlite3.Connection, out_id: int, in_id: int) -> None:
    """Pair two transactions the user says are one transfer, whatever their dates."""
    with atomic(connection):
        fits = connection.execute(
            "SELECT 1 FROM transactions o JOIN transactions i "  # noqa: S608 - constants only
            "ON i.amount_minor = -o.amount_minor AND i.account_id != o.account_id "
            f"{_PAIR_ACCOUNTS} "
            "WHERE o.id = ? AND i.id = ? AND o.amount_minor < 0 AND oa.currency = ia.currency",
            (out_id, in_id),
        ).fetchone()
        if fits is None:
            raise LedgerError(
                "a transfer needs money leaving one account and the same amount arriving in another"
            )
        try:
            connection.execute("INSERT INTO transfers VALUES (?, ?)", (out_id, in_id))
        except sqlite3.IntegrityError as error:
            raise LedgerError("one of these is already part of a transfer") from error
        connection.execute(
            "DELETE FROM rejected_transfers WHERE out_id = ? AND in_id = ?", (out_id, in_id)
        )


def unpair(connection: sqlite3.Connection, out_id: int, in_id: int) -> None:
    """Undo a pair and remember not to make it again."""
    with atomic(connection):
        deleted = connection.execute(
            "DELETE FROM transfers WHERE out_id = ? AND in_id = ?", (out_id, in_id)
        )
        if deleted.rowcount == 0:
            raise LedgerError("these two are not paired")
        connection.execute("INSERT INTO rejected_transfers VALUES (?, ?)", (out_id, in_id))


def _candidates(connection: sqlite3.Connection) -> Iterator[Transfer]:
    """Unpaired matches, closest dates first."""
    query = (
        f"SELECT {_PAIR_COLUMNS} FROM transactions o "  # noqa: S608 - constants only
        "JOIN transactions i ON i.amount_minor = -o.amount_minor "
        "AND i.account_id != o.account_id "
        "AND i.date BETWEEN date(o.date, ?) AND date(o.date, ?) "
        f"{_PAIR_ACCOUNTS} "
        "WHERE o.amount_minor < 0 AND oa.currency = ia.currency "
        "AND o.id NOT IN (SELECT out_id FROM transfers) "
        "AND i.id NOT IN (SELECT in_id FROM transfers) "
        "AND NOT EXISTS (SELECT 1 FROM rejected_transfers r "
        "                WHERE r.out_id = o.id AND r.in_id = i.id) "
        "ORDER BY abs(julianday(i.date) - julianday(o.date)), o.date, o.id, i.id"
    )
    for row in connection.execute(query, (f"-{_DAYS_BEFORE} days", f"+{_DAYS_AFTER} days")):
        yield _transfer(row)


def _one_to_one(candidates: list[Transfer]) -> list[Transfer]:
    used_out: set[int] = set()
    used_in: set[int] = set()
    pairs = []
    for candidate in candidates:
        if candidate.out_id not in used_out and candidate.in_id not in used_in:
            used_out.add(candidate.out_id)
            used_in.add(candidate.in_id)
            pairs.append(candidate)
    return pairs


def _transfer(row: sqlite3.Row) -> Transfer:
    return Transfer(
        **{
            **dict(row),
            "out_date": date.fromisoformat(row["out_date"]),
            "in_date": date.fromisoformat(row["in_date"]),
        }
    )
