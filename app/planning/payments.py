"""Known upcoming costs that happen once.

A payment counts against its month until the user removes it, normally once the real
transaction has been imported. Nothing is removed automatically, even after its date.
"""

import sqlite3
from dataclasses import dataclass
from datetime import date

from app.classify import buckets, categories
from app.classify.categories import category_id
from app.database import PotwiseError

_MOST_YEARS_AWAY = 10


@dataclass(frozen=True, slots=True)
class PlannedPayment:
    date: date
    name: str
    category: str
    amount: int
    """Minor units, positive, in the currency that reports use."""


@dataclass(frozen=True, slots=True)
class SavedPayment:
    id: int
    payment: PlannedPayment


def add_payment(connection: sqlite3.Connection, payment: PlannedPayment) -> None:
    name, category = check_payment(connection, payment)
    connection.execute(
        "INSERT INTO planned_payments (date, name, category_id, amount_minor) VALUES (?, ?, ?, ?)",
        (payment.date.isoformat(), name, category, payment.amount),
    )


def check_payment(connection: sqlite3.Connection, payment: PlannedPayment) -> tuple[str, int]:
    """Its tidied name and the ID of its category, or an error if something is wrong with it."""
    name = " ".join(payment.name.split())
    if not name:
        raise PotwiseError("a payment needs a name")
    if payment.amount <= 0:
        raise PotwiseError("the amount must be more than zero")
    if abs(payment.date.year - date.today().year) > _MOST_YEARS_AWAY:
        raise PotwiseError(f"{payment.date} is more than {_MOST_YEARS_AWAY} years away")
    category = category_id(connection, payment.category)
    if payment.category not in spending_categories(connection):
        raise PotwiseError(f"{payment.category} is not a spending category")
    return name, category


def remove_payment(connection: sqlite3.Connection, payment_id: int) -> None:
    connection.execute("DELETE FROM planned_payments WHERE id = ?", (payment_id,))


def payments(connection: sqlite3.Connection) -> list[SavedPayment]:
    """Payments still to be made, earliest first."""
    rows = connection.execute(
        "SELECT p.id, p.date, p.name, c.name AS category, p.amount_minor FROM planned_payments p "
        "JOIN categories c ON c.id = p.category_id "
        "ORDER BY p.date, p.id"
    )
    return [
        SavedPayment(
            row["id"],
            PlannedPayment(
                date.fromisoformat(row["date"]), row["name"], row["category"], row["amount_minor"]
            ),
        )
        for row in rows
    ]


def spending_categories(connection: sqlite3.Connection) -> set[str]:
    spending = {bucket.name for bucket in buckets(connection) if bucket.kind == "spending"}
    return {item.name for item in categories(connection) if item.bucket in spending}
