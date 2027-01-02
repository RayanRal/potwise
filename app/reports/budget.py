"""How much of the salary went where, and how much room is left.

Amounts are in minor units (pence) and positive in the bucket's own direction: money spent,
money saved or money earned. Transfers between the user's own accounts are never counted.
Tax with a period counts in the months it covers, not on the day it was paid.
"""

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from app.planning import expected_payments, first_recurring_month
from app.taxes import SPREAD_IDS, SpreadTransaction, spread_transactions


@dataclass(frozen=True, slots=True)
class CategoryTotal:
    name: str
    amount: int


@dataclass(frozen=True, slots=True)
class BucketTotal:
    name: str
    kind: str
    target_percent: int | None
    amount: int
    categories: tuple[CategoryTotal, ...]
    planned: int = 0
    """Upcoming payments, not part of the amount."""


@dataclass(frozen=True, slots=True)
class BudgetReport:
    currency: str
    salary: int
    buckets: tuple[BucketTotal, ...]
    hidden_one_offs: int
    """How many one-offs were left out of the totals."""
    unsorted_count: int
    unsorted_amount: int
    """Money in minus money out, for transactions without a category yet."""
    other_currencies: tuple[str, ...]
    """Accounts in these currencies are not included."""
    spread: tuple[SpreadTransaction, ...]
    """Transactions counted here because of the period they cover."""

    def spent(self) -> int:
        return sum(bucket.amount for bucket in self.buckets if bucket.kind == "spending")


@dataclass(frozen=True, slots=True)
class SalaryBasis:
    """The salary that a month is measured against."""

    month: str
    amount: int

    def share(self, amount: int) -> float:
        return amount / self.amount * 100

    def room(self, bucket: BucketTotal) -> int | None:
        """What is left of the target after upcoming payments; negative once it is passed."""
        if bucket.target_percent is None:
            return None
        return round(self.amount * bucket.target_percent / 100) - bucket.amount - bucket.planned


def available_months(connection: sqlite3.Connection, include_planned: bool = False) -> list[str]:
    """Months from the first transaction to the last, as "2026-01", including empty ones.

    Upcoming payments can widen the range. Monthly ones add the month after the statements,
    or the one they start in if that is later.
    """
    first, last = connection.execute(
        "SELECT substr(min(date), 1, 7), substr(max(date), 1, 7) FROM "
        "(SELECT date FROM transactions UNION ALL SELECT date FROM planned_payments WHERE ?)",
        (include_planned,),
    ).fetchone()
    if first is None:
        return []
    if include_planned and (starts := first_recurring_month(connection)):
        reached = connection.execute("SELECT substr(max(date), 1, 7) FROM transactions").fetchone()[
            0
        ]
        following = f"{date.fromisoformat(f'{reached or starts}-01') + timedelta(days=31):%Y-%m}"
        last = max(last, starts, following)
    months = []
    year, month = map(int, first.split("-"))
    while (current := f"{year:04}-{month:02}") <= last:
        months.append(current)
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return months


def budget_report(
    connection: sqlite3.Connection, months: Sequence[str], include_one_offs: bool = False
) -> BudgetReport:
    currency, others = _currencies(connection)
    marks = ", ".join("?" * len(months))
    rows = connection.execute(
        "SELECT t.category_id, t.one_off, "  # noqa: S608 - only "?" marks
        "sum(t.amount_minor) AS amount, sum(NOT t.is_part) AS count FROM counted t "
        "JOIN accounts a ON a.id = t.account_id "
        f"WHERE a.currency = ? AND substr(t.date, 1, 7) IN ({marks}) "
        "AND t.id NOT IN (SELECT out_id FROM transfers UNION SELECT in_id FROM transfers) "
        f"AND (t.is_part OR t.id NOT IN ({SPREAD_IDS})) "
        "GROUP BY t.category_id, t.one_off",
        (currency, *months),
    ).fetchall()

    regular = {row["category_id"]: row["amount"] for row in rows if not row["one_off"]}
    amounts = dict(regular)
    if include_one_offs:
        for row in rows:
            if row["one_off"]:
                amounts[row["category_id"]] = amounts.get(row["category_id"], 0) + row["amount"]

    spread = spread_transactions(connection, months, currency)
    for item in spread:
        amounts[item.category_id] = amounts.get(item.category_id, 0) + item.share(months)

    planned = dict(
        connection.execute(
            "SELECT c.bucket_id, sum(p.amount_minor) FROM planned_payments p "  # noqa: S608
            "JOIN categories c ON c.id = p.category_id "
            f"WHERE substr(p.date, 1, 7) IN ({marks}) GROUP BY c.bucket_id",
            tuple(months),
        ).fetchall()
    )
    category_rows = connection.execute(
        "SELECT id, bucket_id, name, is_salary FROM categories"
    ).fetchall()
    bucket_of = {row["name"]: row["bucket_id"] for row in category_rows}
    for expected in expected_payments(connection, currency, max(months)) if months else ():
        if expected.is_due() and f"{expected.date:%Y-%m}" in months:
            bucket_id = bucket_of[expected.category]
            planned[bucket_id] = planned.get(bucket_id, 0) + expected.amount
    buckets = []
    for bucket in connection.execute("SELECT * FROM buckets ORDER BY id"):
        sign = 1 if bucket["kind"] == "income" else -1
        totals = [
            CategoryTotal(row["name"], sign * amounts[row["id"]])
            for row in category_rows
            if row["bucket_id"] == bucket["id"] and row["id"] in amounts
        ]
        if bucket["kind"] != "ignored":
            buckets.append(
                BucketTotal(
                    bucket["name"],
                    bucket["kind"],
                    bucket["target_percent"],
                    sum(total.amount for total in totals),
                    tuple(sorted(totals, key=lambda total: (-total.amount, total.name))),
                    planned.get(bucket["id"], 0),
                )
            )

    return BudgetReport(
        currency=currency,
        salary=sum(regular.get(row["id"], 0) for row in category_rows if row["is_salary"]),
        buckets=tuple(buckets),
        hidden_one_offs=0
        if include_one_offs
        else sum(row["count"] for row in rows if row["one_off"]),
        unsorted_count=sum(row["count"] for row in rows if row["category_id"] is None),
        unsorted_amount=amounts.get(None, 0),
        other_currencies=others,
        spread=tuple(spread),
    )


def salary_basis(connection: sqlite3.Connection, month: str) -> SalaryBasis | None:
    """This month's salary or, before payday, the last one received."""
    currency, _ = _currencies(connection)
    row = connection.execute(
        "SELECT substr(t.date, 1, 7) AS month, sum(t.amount_minor) AS amount FROM counted t "
        "JOIN accounts a ON a.id = t.account_id "
        "JOIN categories c ON c.id = t.category_id "
        "WHERE c.is_salary AND NOT t.one_off AND a.currency = ? AND substr(t.date, 1, 7) <= ? "
        "GROUP BY 1 HAVING amount > 0 ORDER BY 1 DESC",
        (currency, month),
    ).fetchone()
    return SalaryBasis(row["month"], row["amount"]) if row else None


def report_currency(connection: sqlite3.Connection) -> str:
    return _currencies(connection)[0]


def _currencies(connection: sqlite3.Connection) -> tuple[str, tuple[str, ...]]:
    """The first account's currency, which reports use, and any others."""
    found = [
        row[0]
        for row in connection.execute(
            "SELECT currency FROM accounts GROUP BY currency ORDER BY min(id)"
        )
    ]
    return (found[0], tuple(found[1:])) if found else ("GBP", ())
