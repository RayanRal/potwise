"""The total over time, and what a yearly share of it would come to."""

import re
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal

from app.database import PotwiseError, atomic
from app.importers.base import StatementError, parse_amount
from app.investments.holdings import SavedHolding
from app.investments.snapshots import Snapshot, check_day


@dataclass(frozen=True, slots=True)
class Point:
    date: date
    total: int


@dataclass(frozen=True, slots=True)
class YearlyGoal:
    """How much could be taken out each year, compared with what the user needs."""

    percent: Decimal
    minimum: int | None
    """The user's own number, used unless the need is worked out from spending."""
    from_spending: bool = True
    buckets: tuple[str, ...] = ()
    """Spending buckets that are needs. Empty until the user chooses."""

    def income(self, total: int) -> int:
        return int((total * self.percent / 100).to_integral_value(ROUND_HALF_UP))


def progress(
    held: Sequence[SavedHolding],
    saved: Sequence[Snapshot],
    earlier: Sequence[Point],
    include_all: bool = False,
) -> list[Point]:
    """Totals by date, oldest first. A snapshot replaces an earlier total of the same day.

    Earlier totals say nothing about what was left out of them, so they are only
    comparable with totals of the holdings that count.
    """
    counted = {item.id for item in held if include_all or item.holding.counts}
    totals = {} if include_all else {point.date: point.total for point in earlier}
    totals |= {item.date: item.total(counted) for item in saved if item.values.keys() & counted}
    return [Point(day, totals[day]) for day in sorted(totals)]


def earlier_totals(connection: sqlite3.Connection) -> list[Point]:
    """Totals from before the user kept snapshots here, oldest first."""
    rows = connection.execute("SELECT date, total_minor FROM earlier_totals ORDER BY date")
    return [Point(date.fromisoformat(row["date"]), row["total_minor"]) for row in rows]


def add_earlier_totals(connection: sqlite3.Connection, text: str) -> int:
    """Read lines like "01/04/2023 £171,496" copied from a spreadsheet, all or none.

    A date that is already there gets the new total. Returns how many lines were read.
    """
    points: dict[date, int] = {}
    lines = [line.strip() for line in text.splitlines()]
    for number, line in enumerate(lines, start=1):
        if not line or (number == 1 and not re.search(r"\d", line)):  # a heading
            continue
        day_text, _, amount_text = line.partition("\t" if "\t" in line else " ")
        try:
            day = _day(day_text.strip())
            amount = parse_amount(amount_text) * 100
        except (ValueError, StatementError) as error:
            raise PotwiseError(
                f"line {number}, {line!r}, is not a date like 01/04/2023 and a total"
            ) from error
        check_day(day)
        if day in points:
            raise PotwiseError(f"{day} is there twice")
        points[day] = int(amount.to_integral_value(ROUND_HALF_UP))
    if not points:
        raise PotwiseError("there are no totals to add")
    with atomic(connection):
        connection.executemany(
            "INSERT OR REPLACE INTO earlier_totals (date, total_minor) VALUES (?, ?)",
            [(str(day), total) for day, total in points.items()],
        )
    return len(points)


def delete_earlier_total(connection: sqlite3.Connection, day: date) -> None:
    connection.execute("DELETE FROM earlier_totals WHERE date = ?", (str(day),))


def yearly_goal(connection: sqlite3.Connection) -> YearlyGoal:
    row = connection.execute("SELECT * FROM yearly_goal").fetchone()
    names = connection.execute(
        "SELECT b.name FROM needed_buckets n JOIN buckets b ON b.id = n.bucket_id ORDER BY b.id"
    )
    return YearlyGoal(
        Decimal(row["percent"]),
        row["minimum_minor"],
        bool(row["from_spending"]),
        tuple(name for (name,) in names),
    )


def set_yearly_goal(connection: sqlite3.Connection, goal: YearlyGoal) -> None:
    if not 0 < goal.percent <= 100:
        raise PotwiseError("the yearly share must be above 0 and at most 100 percent")
    if goal.minimum is not None and goal.minimum <= 0:
        raise PotwiseError("the yearly minimum must be more than zero")
    if goal.from_spending and not goal.buckets:
        raise PotwiseError("choose at least one kind of spending")
    if not goal.from_spending and goal.minimum is None:
        raise PotwiseError("your own number is missing")
    with atomic(connection):
        connection.execute(
            "UPDATE yearly_goal SET percent = ?, minimum_minor = ?, from_spending = ?",
            (str(goal.percent), goal.minimum, goal.from_spending),
        )
        connection.execute("DELETE FROM needed_buckets")
        for name in goal.buckets:
            saved = connection.execute(
                "INSERT INTO needed_buckets SELECT id FROM buckets "
                "WHERE name = ? AND kind = 'spending'",
                (name,),
            )
            if saved.rowcount == 0:
                raise PotwiseError(f"there is no spending bucket called {name!r}")


def _day(text: str) -> date:
    if "/" in text:
        return datetime.strptime(text, "%d/%m/%Y").date()
    return date.fromisoformat(text)
