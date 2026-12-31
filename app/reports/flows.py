"""Money the statements show going into savings and investments."""

import sqlite3
from dataclasses import dataclass
from datetime import date

from app.reports.budget import report_currency


@dataclass(frozen=True, slots=True)
class SavedMoney:
    amount: int
    """Money put in, less money taken out."""
    unsorted_count: int
    """Transactions without a category, any of which could belong here."""


def statement_dates(connection: sqlite3.Connection) -> tuple[date, date] | None:
    """The first and last day with a transaction."""
    first, last = connection.execute("SELECT min(date), max(date) FROM transactions").fetchone()
    return (date.fromisoformat(first), date.fromisoformat(last)) if first else None


def money_saved(connection: sqlite3.Connection, after: date, until: date) -> SavedMoney:
    """Transactions in saving buckets later than one day and up to another, one-offs included."""
    row = connection.execute(
        "SELECT coalesce(sum(CASE WHEN b.kind = 'saving' THEN -t.amount_minor END), 0) AS amount, "
        "count(*) FILTER (WHERE k.transaction_id IS NULL) AS unsorted FROM transactions t "
        "JOIN accounts a ON a.id = t.account_id "
        "LEFT JOIN classifications k ON k.transaction_id = t.id "
        "LEFT JOIN categories c ON c.id = k.category_id LEFT JOIN buckets b ON b.id = c.bucket_id "
        "WHERE a.currency = ? AND t.date > ? AND t.date <= ? "
        "AND t.id NOT IN (SELECT out_id FROM transfers UNION SELECT in_id FROM transfers)",
        (report_currency(connection), str(after), str(until)),
    ).fetchone()
    return SavedMoney(row["amount"], row["unsorted"])
