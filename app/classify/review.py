"""The queue of transactions no rule recognised, and the user's own choices."""

import re
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass

from app.classify.categories import category_id
from app.classify.model import suggest_categories
from app.classify.rules import TEXT, Rule, add_rule, apply_rules
from app.database import PotwiseError, atomic

_CARD_READER = re.compile(r"^(SQ|TST|SUMUP|ZETTLE|PAYPAL|EB|SP)(\s*[*_-]+\s*|\s+(?=\*))\*?", re.I)


@dataclass(frozen=True, slots=True)
class ReviewGroup:
    """Unsorted transactions with the same description."""

    description: str
    details: str
    transaction_ids: tuple[int, ...]
    first_date: str
    last_date: str
    amount_minor: int
    currency: str
    suggestion: str | None
    pattern: str


def review_queue(connection: sqlite3.Connection) -> list[ReviewGroup]:
    """Unsorted transactions, largest amounts first."""
    rows = connection.execute(
        f"SELECT t.*, {TEXT} AS text, a.currency FROM transactions t "  # noqa: S608
        "JOIN accounts a ON a.id = t.account_id "
        "WHERE t.id NOT IN (SELECT transaction_id FROM classifications) "
        "AND t.id NOT IN (SELECT out_id FROM transfers UNION SELECT in_id FROM transfers) "
        "ORDER BY t.date, t.id"
    ).fetchall()
    groups: dict[tuple[str, bool, str], list[sqlite3.Row]] = {}
    for row in rows:
        key = (row["description"], row["amount_minor"] > 0, row["currency"])
        groups.setdefault(key, []).append(row)

    suggestions = suggest_categories(
        connection, [(group[-1]["text"], group[-1]["amount_minor"]) for group in groups.values()]
    )
    queue = [
        ReviewGroup(
            description=group[-1]["description"],
            details=group[-1]["details"],
            transaction_ids=tuple(row["id"] for row in group),
            first_date=group[0]["date"],
            last_date=group[-1]["date"],
            amount_minor=sum(row["amount_minor"] for row in group),
            currency=group[-1]["currency"],
            suggestion=suggestion,
            pattern=suggest_pattern(group[-1]["description"]),
        )
        for group, suggestion in zip(groups.values(), suggestions, strict=True)
    ]
    return sorted(queue, key=lambda group: -abs(group.amount_minor))


def review_count(connection: sqlite3.Connection) -> int:
    """How long the queue is, without working out any suggestions."""
    count: int = connection.execute(
        "SELECT count(*) FROM (SELECT DISTINCT t.description, t.amount_minor > 0, a.currency "
        "FROM transactions t JOIN accounts a ON a.id = t.account_id "
        "WHERE t.id NOT IN (SELECT transaction_id FROM classifications) "
        "AND t.id NOT IN (SELECT out_id FROM transfers UNION SELECT in_id FROM transfers))"
    ).fetchone()[0]
    return count


def suggest_pattern(description: str) -> str:
    """Guess the merchant's name, dropping card-reader prefixes, branch numbers and towns."""
    name = _CARD_READER.sub("", description).strip()
    words: list[str] = []
    for word in name.split():
        if words and (len(words) == 3 or any(character.isdigit() for character in word)):
            break
        words.append(word)
    return " ".join(words) or description


def choose(
    connection: sqlite3.Connection, transaction_ids: Sequence[int], category: str, one_off: bool
) -> None:
    """Record the user's choice for exactly these transactions."""
    with atomic(connection):
        chosen = category_id(connection, category)
        for transaction_id in transaction_ids:
            check_can_sort(connection, transaction_id)
            connection.execute(
                "INSERT OR REPLACE INTO classifications VALUES (?, ?, ?, NULL)",
                (transaction_id, chosen, one_off),
            )


def choose_for_similar(
    connection: sqlite3.Connection, transaction_ids: Sequence[int], rule: Rule
) -> None:
    """Turn the user's choice into a rule, which must cover the transactions it came from."""
    pattern = rule.compiled()
    with atomic(connection):
        for transaction_id in transaction_ids:
            check_can_sort(connection, transaction_id)
            text = connection.execute(
                f"SELECT {TEXT} FROM transactions t WHERE t.id = ?",  # noqa: S608
                (transaction_id,),
            ).fetchone()[0]
            if not pattern.search(text):
                raise PotwiseError(f"{rule.pattern!r} does not match {text!r}")
            connection.execute(
                "DELETE FROM classifications WHERE transaction_id = ?", (transaction_id,)
            )
        add_rule(connection, rule)


def undo_choice(connection: sqlite3.Connection, transaction_id: int) -> None:
    """Forget the user's choice and let the rules decide again."""
    with atomic(connection):
        connection.execute(
            "DELETE FROM classifications WHERE transaction_id = ?", (transaction_id,)
        )
        apply_rules(connection)


def check_can_sort(connection: sqlite3.Connection, transaction_id: int) -> None:
    if not connection.execute(
        "SELECT 1 FROM transactions WHERE id = ?", (transaction_id,)
    ).fetchone():
        raise PotwiseError(f"there is no transaction {transaction_id}")
    if connection.execute(
        "SELECT 1 FROM transfers WHERE ? IN (out_id, in_id)", (transaction_id,)
    ).fetchone():
        raise PotwiseError("this is a transfer between your own accounts; unpair it first")
