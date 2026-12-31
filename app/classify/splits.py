"""Counting part of one transaction in another category, such as the bonus in a salary."""

import sqlite3
from dataclasses import dataclass

from app.classify.categories import category_id
from app.classify.review import check_can_sort
from app.database import PotwiseError, atomic


@dataclass(frozen=True, slots=True)
class Part:
    category: str
    amount: int
    """Minor units, negative when paid, like the transaction itself."""


def parts(connection: sqlite3.Connection) -> dict[int, list[Part]]:
    """All parts by transaction ID."""
    found: dict[int, list[Part]] = {}
    for row in connection.execute(
        "SELECT p.transaction_id, c.name, p.amount_minor FROM split_parts p "
        "JOIN categories c ON c.id = p.category_id ORDER BY p.transaction_id, c.id"
    ):
        found.setdefault(row["transaction_id"], []).append(Part(row["name"], row["amount_minor"]))
    return found


def split_off(
    connection: sqlite3.Connection, transaction_id: int, category: str, amount: int
) -> None:
    """Count this much of a transaction, given without a sign, in another category."""
    if amount <= 0:
        raise PotwiseError("the part must be more than zero")
    with atomic(connection):
        check_can_sort(connection, transaction_id)
        join_back(connection, transaction_id, category)
        left, main = connection.execute(
            "SELECT t.amount_minor, c.name FROM counted t "
            "LEFT JOIN categories c ON c.id = t.category_id WHERE t.id = ? AND NOT t.is_part",
            (transaction_id,),
        ).fetchone()
        if category == main:
            raise PotwiseError(f"it already counts as {main}")
        if amount >= abs(left):
            raise PotwiseError("the part must be less than what is left of the whole amount")
        connection.execute(
            "INSERT INTO split_parts VALUES (?, ?, ?)",
            (transaction_id, category_id(connection, category), amount if left > 0 else -amount),
        )


def join_back(connection: sqlite3.Connection, transaction_id: int, category: str) -> None:
    """Undo a split."""
    connection.execute(
        "DELETE FROM split_parts WHERE transaction_id = ? AND category_id = ?",
        (transaction_id, category_id(connection, category)),
    )
