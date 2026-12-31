"""Rules that sort transactions by their text. The first matching rule wins."""

import re
import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date

from app.classify.categories import category_id
from app.database import PotwiseError, atomic

# What rules see: the description, the details and any foreign amount, e.g. "Lawson ¥1,133".
TEXT = "trim(t.description || ' ' || t.details || ' ' || coalesce(t.original_amount, ''))"


@dataclass(frozen=True, slots=True)
class Rule:
    pattern: str
    category: str
    is_regex: bool = False
    """Plain patterns match whole words, so "TFL" does not match "NETFLIX"."""
    one_off: bool = False
    direction: str | None = None
    """"in" or "out" to match only money arriving or leaving."""
    date_from: date | None = None
    date_to: date | None = None

    def compiled(self) -> re.Pattern[str]:
        if not self.pattern.strip():
            raise PotwiseError("a rule needs some text to look for")
        if self.is_regex:
            try:
                return re.compile(self.pattern, re.IGNORECASE)
            except re.error as error:
                raise PotwiseError(f"{self.pattern!r} is not a valid pattern: {error}") from error
        words = r"\s+".join(re.escape(word) for word in self.pattern.split())
        return re.compile(rf"(?<!\w){words}(?!\w)", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class SavedRule:
    id: int
    rule: Rule
    uses: int


def rules(connection: sqlite3.Connection) -> list[SavedRule]:
    """All rules in the order they are tried."""
    rows = connection.execute(
        "SELECT r.*, c.name AS category, "
        "(SELECT count(*) FROM classifications k WHERE k.rule_id = r.id) AS uses "
        "FROM rules r JOIN categories c ON c.id = r.category_id ORDER BY r.position, r.id"
    )
    return [
        SavedRule(
            row["id"],
            Rule(
                pattern=row["pattern"],
                category=row["category"],
                is_regex=bool(row["is_regex"]),
                one_off=bool(row["one_off"]),
                direction=row["direction"],
                date_from=_date(row["date_from"]),
                date_to=_date(row["date_to"]),
            ),
            row["uses"],
        )
        for row in rows
    ]


def add_rules(connection: sqlite3.Connection, new: Sequence[Rule]) -> None:
    """Put rules ahead of all existing ones, replacing any that look for the same thing."""
    with atomic(connection):
        first = connection.execute("SELECT coalesce(min(position), 0) FROM rules").fetchone()[0]
        for position, rule in enumerate(new, start=first - len(new)):
            rule.compiled()
            if rule.direction not in (None, "in", "out"):
                raise PotwiseError(f"{rule.pattern!r}: the direction must be 'in' or 'out'")
            looks_for = (
                rule.pattern,
                rule.is_regex,
                rule.direction,
                rule.date_from and rule.date_from.isoformat(),
                rule.date_to and rule.date_to.isoformat(),
            )
            for old in connection.execute(
                "SELECT id FROM rules WHERE pattern = ? AND is_regex = ? AND direction IS ? "
                "AND date_from IS ? AND date_to IS ?",
                looks_for,
            ).fetchall():
                _delete(connection, old["id"])
            connection.execute(
                "INSERT INTO rules (pattern, is_regex, direction, date_from, date_to, "
                "position, category_id, one_off) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (*looks_for, position, category_id(connection, rule.category), rule.one_off),
            )


def add_rule(connection: sqlite3.Connection, rule: Rule) -> None:
    with atomic(connection):
        add_rules(connection, [rule])
        apply_rules(connection)


def delete_rule(connection: sqlite3.Connection, rule_id: int) -> None:
    with atomic(connection):
        _delete(connection, rule_id)
        apply_rules(connection)


def find_rule(connection: sqlite3.Connection) -> Callable[[str, int, str], SavedRule | None]:
    """Get a function that finds the first rule for a transaction's date, amount and text."""
    ready = [(saved, saved.rule.compiled()) for saved in rules(connection)]

    def find(day_text: str, amount: int, text: str) -> SavedRule | None:
        day = date.fromisoformat(day_text)
        direction = "in" if amount > 0 else "out"
        for saved, pattern in ready:
            rule = saved.rule
            if (
                rule.direction in (None, direction)
                and (rule.date_from is None or day >= rule.date_from)
                and (rule.date_to is None or day <= rule.date_to)
                and pattern.search(text)
            ):
                return saved
        return None

    return find


def apply_rules(connection: sqlite3.Connection) -> None:
    """Sort everything again, except what the user chose by hand and paired transfers."""
    with atomic(connection):
        connection.execute("DELETE FROM classifications WHERE rule_id IS NOT NULL")
        find = find_rule(connection)
        found = []
        for row in connection.execute(
            f"SELECT t.id, t.date, t.amount_minor, {TEXT} AS text FROM transactions t "  # noqa: S608
            "WHERE t.id NOT IN (SELECT transaction_id FROM classifications) "
            "AND t.id NOT IN (SELECT out_id FROM transfers UNION SELECT in_id FROM transfers)"
        ).fetchall():
            if saved := find(row["date"], row["amount_minor"], row["text"]):
                category = category_id(connection, saved.rule.category)
                found.append((row["id"], category, saved.rule.one_off, saved.id))
        connection.executemany("INSERT INTO classifications VALUES (?, ?, ?, ?)", found)


def _delete(connection: sqlite3.Connection, rule_id: int) -> None:
    connection.execute("DELETE FROM classifications WHERE rule_id = ?", (rule_id,))
    connection.execute("DELETE FROM rules WHERE id = ?", (rule_id,))


def _date(text: str | None) -> date | None:
    return date.fromisoformat(text) if text else None
