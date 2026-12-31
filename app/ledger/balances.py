"""What is in each account now: the last known balance and what happened since."""

import sqlite3
from dataclasses import dataclass
from datetime import date

from app.database import PotwiseError


@dataclass(frozen=True, slots=True)
class AccountBalance:
    id: int
    name: str
    currency: str
    amount: int | None
    """Minor units, below zero when money is owed. None until a balance is known."""
    updated: date | None
    """The last day that a statement, or the user, says something about."""


def account_balances(connection: sqlite3.Connection) -> list[AccountBalance]:
    rows = connection.execute(
        "SELECT a.id, a.name, a.currency, max(max(t.date), coalesce(a.balance_date, '')) AS both, "
        "coalesce(max(t.date), a.balance_date) AS either, a.balance_minor + "
        "coalesce(sum(t.amount_minor) FILTER (WHERE t.date > a.balance_date), 0) AS amount "
        "FROM accounts a LEFT JOIN transactions t ON t.account_id = a.id "
        "GROUP BY a.id ORDER BY a.id"
    )
    return [
        AccountBalance(
            row["id"],
            row["name"],
            row["currency"],
            row["amount"],
            date.fromisoformat(day) if (day := row["both"] or row["either"]) else None,
        )
        for row in rows
    ]


def set_balance(connection: sqlite3.Connection, account_id: int, day: date, amount: int) -> None:
    """Say what was in the account at the end of a day, replacing what was known before."""
    if day > date.today():
        raise PotwiseError(f"{day} is in the future")
    saved = connection.execute(
        "UPDATE accounts SET balance_minor = ?, balance_date = ? WHERE id = ?",
        (amount, str(day), account_id),
    )
    if saved.rowcount == 0:
        raise PotwiseError("there is no such account")
