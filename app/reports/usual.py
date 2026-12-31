"""How a month's spending differs from a usual month.

Usual is worked out per category, as the middle value of the last six months, so that one
holiday or a new sofa does not change it. A month that is not over yet is compared with the
same number of days of the earlier ones.
"""

import sqlite3
from calendar import monthrange
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from statistics import median

from app.reports.budget import available_months, report_currency
from app.reports.flows import statement_dates
from app.reports.yearly import SLACK

_MONTHS = 6
_FEWEST_MONTHS = 3


@dataclass(frozen=True, slots=True)
class Purchase:
    date: date
    description: str
    amount: int


@dataclass(frozen=True, slots=True)
class Change:
    """One category. Amounts have refunds taken off; counts and averages leave refunds out."""

    category: str
    amount: int
    usual: int
    count: int
    usual_count: int
    average: int
    usual_average: int
    largest: Purchase | None

    @property
    def difference(self) -> int:
        return self.amount - self.usual


@dataclass(frozen=True, slots=True)
class Comparison:
    until: date | None
    """The last day with a transaction, if the month is not over yet."""
    months: tuple[str, ...]
    """The earlier months that make up a usual one."""
    changes: tuple[Change, ...]
    """Every spending category, from the biggest increase to the biggest decrease."""

    @property
    def amount(self) -> int:
        return sum(change.amount for change in self.changes)

    @property
    def usual(self) -> int:
        return sum(change.usual for change in self.changes)

    @property
    def difference(self) -> int:
        return self.amount - self.usual


def compare_with_usual(
    connection: sqlite3.Connection, month: str, include_one_offs: bool = False
) -> Comparison | None:
    """None without transactions in the month or with too few earlier months."""
    dates = statement_dates(connection)
    if dates is None or not f"{dates[0]:%Y-%m}" < month <= f"{dates[1]:%Y-%m}":
        return None
    first, last = dates
    earlier = [item for item in available_months(connection) if item < month]
    if first.day > SLACK:
        earlier = earlier[1:]
    earlier = earlier[-_MONTHS:]

    is_over = month < f"{last:%Y-%m}" or last.day > monthrange(last.year, last.month)[1] - SLACK
    purchases = _purchases(
        connection, [*earlier, month], 31 if is_over else last.day, include_one_offs
    )
    with_any = {item for months in purchases.values() for item in months}
    earlier = [item for item in earlier if item in with_any]
    if month not in with_any or len(earlier) < _FEWEST_MONTHS:
        return None
    changes = [_change(name, months, month, earlier) for name, months in purchases.items()]
    changes.sort(key=lambda change: (-change.difference, change.category))
    return Comparison(None if is_over else last, tuple(earlier), tuple(changes))


def _change(
    category: str, months: dict[str, list[Purchase]], month: str, earlier: Sequence[str]
) -> Change:
    bought = [item for item in months.get(month, []) if item.amount > 0]
    before = [[item for item in months.get(name, []) if item.amount > 0] for name in earlier]
    all_before = [item for items in before for item in items]
    return Change(
        category=category,
        amount=sum(item.amount for item in months.get(month, [])),
        usual=round(median(sum(item.amount for item in months.get(name, [])) for name in earlier)),
        count=len(bought),
        usual_count=round(median(len(items) for items in before)),
        average=_average(bought),
        usual_average=_average(all_before),
        largest=max(bought, key=lambda item: item.amount, default=None),
    )


def _average(items: Sequence[Purchase]) -> int:
    return round(sum(item.amount for item in items) / len(items)) if items else 0


def _purchases(
    connection: sqlite3.Connection, months: Sequence[str], last_day: int, include_one_offs: bool
) -> dict[str, dict[str, list[Purchase]]]:
    """Spending by category and month, counted the way `budget_report` counts it."""
    marks = ", ".join("?" * len(months))
    rows = connection.execute(
        "SELECT c.name AS category, t.date, t.description, -t.amount_minor AS amount "  # noqa: S608
        "FROM counted t JOIN accounts a ON a.id = t.account_id "
        "JOIN categories c ON c.id = t.category_id JOIN buckets b ON b.id = c.bucket_id "
        "WHERE b.kind = 'spending' AND a.currency = ? AND (? OR NOT t.one_off) "
        f"AND substr(t.date, 1, 7) IN ({marks}) AND CAST(substr(t.date, 9) AS INTEGER) <= ? "
        "AND t.id NOT IN (SELECT out_id FROM transfers UNION SELECT in_id FROM transfers) "
        "ORDER BY t.date, t.id",
        (report_currency(connection), include_one_offs, *months, last_day),
    )
    found: dict[str, dict[str, list[Purchase]]] = defaultdict(lambda: defaultdict(list))
    for row in rows:
        found[row["category"]][row["date"][:7]].append(
            Purchase(date.fromisoformat(row["date"]), row["description"], row["amount"])
        )
    return found
