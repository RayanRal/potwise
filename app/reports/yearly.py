"""What a year of ordinary spending costs, going by the latest full months."""

import sqlite3
from calendar import monthrange
from collections.abc import Collection
from dataclasses import dataclass

from app.reports.budget import BudgetReport, available_months, budget_report
from app.reports.flows import statement_dates

_MONTHS = 12
_SLACK = 3
"""Statements rarely have a transaction on the very first and last day of a month."""


@dataclass(frozen=True, slots=True)
class YearlySpending:
    months: tuple[str, ...]
    """The months it is worked out from, at most twelve."""
    report: BudgetReport
    """Totals of those months, without one-offs."""

    def a_year(self, amount: int) -> int:
        return round(amount * _MONTHS / len(self.months))

    def needed(self, buckets: Collection[str]) -> int:
        """A year of spending in these buckets."""
        return self.a_year(
            sum(bucket.amount for bucket in self.report.buckets if bucket.name in buckets)
        )

    def is_full_year(self) -> bool:
        return len(self.months) == _MONTHS


def yearly_spending(connection: sqlite3.Connection) -> YearlySpending | None:
    """None until there is a full month of statements."""
    dates = statement_dates(connection)
    if dates is None:
        return None
    first, last = dates
    months = available_months(connection)
    if last.day <= monthrange(last.year, last.month)[1] - _SLACK:
        months = months[:-1]
    if first.day > _SLACK:
        months = months[1:]
    months = months[-_MONTHS:]
    return YearlySpending(tuple(months), budget_report(connection, months)) if months else None
