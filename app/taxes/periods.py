"""Spreading a payment equally over the months it covers, instead of the day it was paid.

Only income categories other than salary can be spread: that is where tax is kept, and
salary has to stay in its own month because budgets are measured against it.
"""

import re
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass

from app.database import PotwiseError

_MOST_MONTHS = 120
_MONTH = re.compile(r"[12]\d{3}-(0[1-9]|1[0-2])")

# Conditions for a transaction t, its category c and that category's bucket b.
CAN_SPREAD = (
    "(b.kind = 'income' AND NOT c.is_salary "
    "AND t.id NOT IN (SELECT out_id FROM transfers UNION SELECT in_id FROM transfers))"
)
_SPREAD = (
    "FROM covered_periods v JOIN transactions t ON t.id = v.transaction_id "
    "JOIN accounts a ON a.id = t.account_id "
    "JOIN classifications k ON k.transaction_id = t.id "
    "JOIN categories c ON c.id = k.category_id JOIN buckets b ON b.id = c.bucket_id "
    f"WHERE {CAN_SPREAD}"
)
SPREAD_IDS = f"SELECT t.id {_SPREAD}"
"""Transactions that reports must not count on the day they were paid."""


@dataclass(frozen=True, slots=True)
class SpreadTransaction:
    id: int
    date: str
    description: str
    category_id: int
    category: str
    amount: int
    """The whole amount in minor units, negative when paid."""
    first_month: str
    last_month: str

    def month_count(self) -> int:
        return _number(self.last_month) - _number(self.first_month) + 1

    def share(self, months: Sequence[str]) -> int:
        """The part belonging to these months. All months together give the exact amount."""
        count = self.month_count()
        places = [_number(month) - _number(self.first_month) for month in months]
        return sum(
            self.amount * (place + 1) // count - self.amount * place // count
            for place in places
            if 0 <= place < count
        )


def set_period(
    connection: sqlite3.Connection, transaction_id: int, first_month: str, last_month: str
) -> None:
    """Spread a transaction over the months from first to last, such as "2026-04"."""
    for month in (first_month, last_month):
        if not _MONTH.fullmatch(month):
            raise PotwiseError(f"{month!r} is not a month like 2026-04")
    count = _number(last_month) - _number(first_month) + 1
    if count < 1:
        raise PotwiseError("the last month is before the first")
    if count > _MOST_MONTHS:
        raise PotwiseError(f"a period can be at most {_MOST_MONTHS} months")
    allowed = connection.execute(
        "SELECT 1 FROM transactions t JOIN classifications k ON k.transaction_id = t.id "  # noqa: S608
        "JOIN categories c ON c.id = k.category_id JOIN buckets b ON b.id = c.bucket_id "
        f"WHERE t.id = ? AND {CAN_SPREAD}",
        (transaction_id,),
    ).fetchone()
    if allowed is None:
        raise PotwiseError("only tax and other income apart from salary can cover a period")
    connection.execute(
        "INSERT OR REPLACE INTO covered_periods (transaction_id, first_month, last_month) "
        "VALUES (?, ?, ?)",
        (transaction_id, first_month, last_month),
    )


def clear_period(connection: sqlite3.Connection, transaction_id: int) -> None:
    connection.execute("DELETE FROM covered_periods WHERE transaction_id = ?", (transaction_id,))


def spread_transactions(
    connection: sqlite3.Connection, months: Sequence[str], currency: str
) -> list[SpreadTransaction]:
    """Transactions whose period includes any of these months, by payment date."""
    rows = connection.execute(
        "SELECT t.id, t.date, t.description, c.id AS category_id, c.name AS category, "  # noqa: S608
        f"t.amount_minor AS amount, v.first_month, v.last_month {_SPREAD} "
        "AND a.currency = ? ORDER BY t.date, t.id",
        (currency,),
    )
    found = [SpreadTransaction(**dict(row)) for row in rows]
    return [
        item
        for item in found
        if any(item.first_month <= month <= item.last_month for month in months)
    ]


def _number(month: str) -> int:
    return int(month[:4]) * 12 + int(month[5:])
