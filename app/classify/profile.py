"""Profiles: buckets, categories and rules in a TOML file people can keep, share or change."""

import sqlite3
import tomllib
from datetime import date
from decimal import Decimal, InvalidOperation
from itertools import groupby
from pathlib import Path
from typing import Any

import tomli_w

from app.classify.categories import (
    Bucket,
    Category,
    add_bucket,
    add_category,
    buckets,
    categories,
    category_id,
)
from app.classify.rules import TEXT, Rule, add_rules, apply_rules, rules
from app.database import PotwiseError, atomic

DEFAULTS = Path(__file__).with_name("defaults.toml")

_FIELDS = {
    "buckets": {"name", "kind", "target_percent"},
    "categories": {"name", "bucket", "salary"},
    "rules": {"category", "words", "regex", "one_off", "direction", "from", "to"},
    "corrections": {"date", "amount", "text", "category", "one_off"},
}


def ensure_defaults(connection: sqlite3.Connection) -> None:
    """Give a new database the starter buckets, categories and rules."""
    if connection.execute("SELECT 1 FROM buckets").fetchone() is None:
        load_profile(connection, DEFAULTS.read_text(encoding="utf-8"))


def load_profile(connection: sqlite3.Connection, text: str) -> int:
    """Add a profile on top of what is there; its rules are tried first.

    Returns how many of its corrections had no matching transaction.
    """
    try:
        profile = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise PotwiseError(f"the profile is not valid TOML: {error}") from error
    _check_fields(profile)

    try:
        with atomic(connection):
            for item in profile.get("buckets", []):
                add_bucket(
                    connection, Bucket(item["name"], item["kind"], item.get("target_percent"))
                )
            for item in profile.get("categories", []):
                add_category(
                    connection, Category(item["name"], item["bucket"], item.get("salary", False))
                )
            add_rules(
                connection, [rule for item in profile.get("rules", []) for rule in _rules(item)]
            )
            missing = sum(not _correct(connection, item) for item in profile.get("corrections", []))
            apply_rules(connection)
    except KeyError as error:
        raise PotwiseError(f"an entry in the profile has no {error}") from error
    return missing


def export_profile(connection: sqlite3.Connection, include_corrections: bool = False) -> str:
    """Write everything as TOML. Corrections quote real transactions, so they are optional."""
    profile: dict[str, Any] = {
        "buckets": [
            _without_empty(
                {"name": item.name, "kind": item.kind, "target_percent": item.target_percent}
            )
            for item in buckets(connection)
        ],
        "categories": [
            _without_empty({"name": item.name, "bucket": item.bucket, "salary": item.is_salary})
            for item in categories(connection)
        ],
        "rules": _export_rules([saved.rule for saved in rules(connection)]),
    }
    if include_corrections:
        rows = connection.execute(
            f"SELECT t.date, t.amount_minor, {TEXT} AS text, c.name, k.one_off "  # noqa: S608
            "FROM classifications k JOIN transactions t ON t.id = k.transaction_id "
            "JOIN categories c ON c.id = k.category_id WHERE k.rule_id IS NULL "
            "ORDER BY t.date, t.id"
        )
        profile["corrections"] = [
            _without_empty(
                {
                    "date": date.fromisoformat(row["date"]),
                    "amount": str(Decimal(row["amount_minor"]) / 100),
                    "text": row["text"],
                    "category": row["name"],
                    "one_off": bool(row["one_off"]),
                }
            )
            for row in rows
        ]
    return tomli_w.dumps(profile, multiline_strings=False)


def _check_fields(profile: dict[str, Any]) -> None:
    for section, items in profile.items():
        if section not in _FIELDS:
            raise PotwiseError(f"the profile has an unknown section {section!r}")
        if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
            raise PotwiseError(f"the profile's {section} must be written as [[{section}]]")
        for item in items:
            if unknown := item.keys() - _FIELDS[section]:
                raise PotwiseError(f"unknown field in {section}: {', '.join(sorted(unknown))}")


def _rules(item: dict[str, Any]) -> list[Rule]:
    if ("words" in item) == ("regex" in item):
        raise PotwiseError(f"a rule for {item['category']} needs either words or regex")
    words = item.get("words", [])
    if not isinstance(words, list):
        raise PotwiseError(f"the words of a rule for {item['category']} must be a list")
    return [
        Rule(
            pattern=pattern,
            category=item["category"],
            is_regex="regex" in item,
            one_off=item.get("one_off", False),
            direction=item.get("direction"),
            date_from=item.get("from"),
            date_to=item.get("to"),
        )
        for pattern in (words or [item["regex"]])
    ]


def _export_rules(saved: list[Rule]) -> list[dict[str, Any]]:
    exported = []

    def shared(rule: Rule) -> tuple[Any, ...]:
        only_alone = rule.pattern if rule.is_regex else None
        return (
            rule.category,
            only_alone,
            rule.one_off,
            rule.direction,
            rule.date_from,
            rule.date_to,
        )

    for (category, regex, one_off, direction, date_from, date_to), group in groupby(saved, shared):
        exported.append(
            _without_empty(
                {
                    "category": category,
                    "words": None if regex else [rule.pattern for rule in group],
                    "regex": regex,
                    "one_off": one_off,
                    "direction": direction,
                    "from": date_from,
                    "to": date_to,
                }
            )
        )
    return exported


def _correct(connection: sqlite3.Connection, item: dict[str, Any]) -> bool:
    try:
        amount = int(Decimal(item["amount"]) * 100)
    except (InvalidOperation, TypeError) as error:
        raise PotwiseError(f"not an amount: {item['amount']!r}") from error
    # Identical transactions each have their own entry, so take one not chosen yet.
    row = connection.execute(
        f"SELECT t.id FROM transactions t WHERE t.date = ? AND t.amount_minor = ? AND {TEXT} = ? "  # noqa: S608
        "AND t.id NOT IN (SELECT transaction_id FROM classifications WHERE rule_id IS NULL) "
        "AND t.id NOT IN (SELECT out_id FROM transfers UNION SELECT in_id FROM transfers) "
        "ORDER BY t.id",
        (item["date"].isoformat(), amount, item["text"]),
    ).fetchone()
    if row is None:
        return False
    connection.execute(
        "INSERT OR REPLACE INTO classifications VALUES (?, ?, ?, NULL)",
        (row["id"], category_id(connection, item["category"]), item.get("one_off", False)),
    )
    return True


def _without_empty(item: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in item.items() if value is not None and value is not False}
