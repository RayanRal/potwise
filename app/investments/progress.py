"""The total over time, and what a yearly share of it would come to."""

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from app.database import PotwiseError, atomic
from app.investments.holdings import SavedHolding
from app.investments.snapshots import Snapshot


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
    held: Sequence[SavedHolding], saved: Sequence[Snapshot], include_all: bool = False
) -> list[Point]:
    """Totals of the snapshots, oldest first."""
    counted = {item.id for item in held if include_all or item.holding.counts}
    totals = {item.date: item.total(counted) for item in saved if item.values.keys() & counted}
    return [Point(day, totals[day]) for day in sorted(totals)]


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
