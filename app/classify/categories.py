"""Categories, and the buckets (essentials, leisure...) that group them."""

import sqlite3
from dataclasses import dataclass

from app.database import PotwiseError

KINDS = ("spending", "saving", "income", "ignored")


@dataclass(frozen=True, slots=True)
class Bucket:
    name: str
    kind: str
    target_percent: int | None = None
    """Share of salary: a limit for spending, a goal for saving."""


@dataclass(frozen=True, slots=True)
class Category:
    name: str
    bucket: str
    is_salary: bool = False


def buckets(connection: sqlite3.Connection) -> list[Bucket]:
    rows = connection.execute("SELECT name, kind, target_percent FROM buckets ORDER BY id")
    return [Bucket(*row) for row in rows]


def categories(connection: sqlite3.Connection) -> list[Category]:
    rows = connection.execute(
        "SELECT c.name, b.name, c.is_salary FROM categories c JOIN buckets b ON b.id = c.bucket_id "
        "ORDER BY b.id, c.name COLLATE NOCASE"
    )
    return [Category(name, bucket, bool(is_salary)) for name, bucket, is_salary in rows]


def add_bucket(connection: sqlite3.Connection, bucket: Bucket) -> None:
    """Add a bucket, or update the one with this name."""
    if not bucket.name.strip():
        raise PotwiseError("a bucket needs a name")
    if bucket.kind not in KINDS:
        raise PotwiseError(f"{bucket.name}: the kind must be one of {', '.join(KINDS)}")
    _check_target(bucket.target_percent)
    connection.execute(
        "INSERT INTO buckets (name, kind, target_percent) VALUES (?, ?, ?) "
        "ON CONFLICT (name) DO UPDATE SET kind = excluded.kind, "
        "target_percent = excluded.target_percent",
        (bucket.name.strip(), bucket.kind, bucket.target_percent),
    )


def set_target(connection: sqlite3.Connection, bucket: str, percent: int | None) -> None:
    _check_target(percent)
    updated = connection.execute(
        "UPDATE buckets SET target_percent = ? WHERE name = ?", (percent, bucket)
    )
    if updated.rowcount == 0:
        raise PotwiseError(f"there is no bucket called {bucket!r}")


def add_category(connection: sqlite3.Connection, category: Category) -> None:
    """Add a category, or move the one with this name to another bucket."""
    if not category.name.strip():
        raise PotwiseError("a category needs a name")
    bucket = connection.execute(
        "SELECT id FROM buckets WHERE name = ?", (category.bucket,)
    ).fetchone()
    if bucket is None:
        raise PotwiseError(f"there is no bucket called {category.bucket!r}")
    connection.execute(
        "INSERT INTO categories (name, bucket_id, is_salary) VALUES (?, ?, ?) "
        "ON CONFLICT (name) DO UPDATE SET bucket_id = excluded.bucket_id, "
        "is_salary = excluded.is_salary",
        (category.name.strip(), bucket["id"], category.is_salary),
    )


def category_id(connection: sqlite3.Connection, name: str) -> int:
    row = connection.execute("SELECT id FROM categories WHERE name = ?", (name,)).fetchone()
    if row is None:
        raise PotwiseError(f"there is no category called {name!r}")
    return int(row["id"])


def _check_target(percent: int | None) -> None:
    if percent is not None and not 0 <= percent <= 100:
        raise PotwiseError("a target must be between 0 and 100 percent")
