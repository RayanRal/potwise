"""The start page: what is in every account and holding now, and how the total got there."""

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import Response

from app.investments import Point, holdings, snapshots
from app.ledger import account_balances, balances_on, set_balance
from app.reports import (
    available_months,
    budget_report,
    compare_with_usual,
    report_currency,
    salary_basis,
)
from app.web.chart import Chart, line_chart, spending_chart
from app.web.common import Database, go, minor_units, money, render, short_day
from app.web.findings import finding
from app.web.pots import pots

router = APIRouter()


@dataclass(frozen=True, slots=True)
class _Line:
    id: int
    link: str
    name: str
    kind: str
    amount: int | None
    """In the currency of the line. None when it is not known."""
    currency: str
    value: int | None
    """In the currency of the total. None when it cannot be added up."""
    updated: date | None
    counts: bool = True
    risk: str = ""


@router.get("/")
def overview_page(request: Request, connection: Database) -> Response:
    base = report_currency(connection)
    accounts = _accounts(connection, base)
    held = _holdings(connection)
    if not accounts and not held:
        return render(request, "empty.html", {})
    groups = {"Accounts and cards": accounts, "Investments and savings": held}
    lines = accounts + held
    total = _total(lines, everything=False)
    known = [line for line in lines if line.value is not None and line.updated]
    history = _history(connection, accounts, total, known)
    return render(
        request,
        "overview.html",
        {
            "groups": {
                title: (items, _total(items, everything=False)) for title, items in groups.items()
            },
            "title": _title(history, base) if known else "There are no balances yet.",
            "text": _year_text(history, base),
            "chart": line_chart([(point.date, point.total) for point in history]),
            "latest": _latest_month(connection),
            "split": _split(lines),
            "spending": _spending(connection),
            "everything": _total(lines, everything=True),
            "left_out": any(not line.counts for line in lines),
            "missing": [line.name for line in lines if line.value is None],
            "currency": base,
        },
    )


@router.get("/account")
def account_page(request: Request, connection: Database, id: int) -> Response:
    account = next((item for item in account_balances(connection) if item.id == id), None)
    if account is None:
        raise HTTPException(404, "There is no such account.")
    return render(request, "account.html", {"account": account, "today": date.today()})


@router.post("/account")
def save_balance(
    connection: Database,
    id: Annotated[int, Form()],
    amount: Annotated[str, Form()],
    day: Annotated[date, Form()],
) -> Response:
    set_balance(connection, id, day, minor_units(amount))
    return go("/")


def _history(
    connection: sqlite3.Connection, accounts: Sequence[_Line], total: int, known: Sequence[_Line]
) -> list[Point]:
    """Totals by date up to now, oldest first.

    There is one for each snapshot, together with what was in the accounts that day. A snapshot
    is left out if one of the accounts was not known then.
    """
    totals: dict[date, int] = {}
    in_total = {account.id for account in accounts if account.value is not None}
    counted = {
        item.id
        for item in holdings(connection)
        if item.holding.counts and item.holding.account_id is None
    }
    for snapshot in snapshots(connection):
        then = balances_on(connection, snapshot.date)
        if in_total <= then.keys():
            totals[snapshot.date] = snapshot.total(counted) + sum(
                then[account] for account in in_total
            )
    if known:
        now = max(line.updated for line in known if line.updated)
        totals = {day: amount for day, amount in totals.items() if day < now} | {now: total}
    return [Point(day, totals[day]) for day in sorted(totals)]


def _title(history: Sequence[Point], currency: str) -> str:
    """The total and how it moved since about a month ago."""
    now = history[-1]
    title = f"You have {money(now.total, currency)}"
    before = _before(history, 25) or (history[0] if len(history) > 1 else None)
    if before is None:
        return f"{title}."
    change = now.total - before.total
    if not round(change / 100):
        return f"{title}, the same as on {short_day(before.date)}."
    way = "up" if change > 0 else "down"
    return f"{title}, {way} {money(abs(change), currency)} since {short_day(before.date)}."


def _year_text(history: Sequence[Point], currency: str) -> str:
    before = _before(history, 330)
    if before is None or before == _before(history, 25):
        return ""
    change = history[-1].total - before.total
    more = "more" if change >= 0 else "less"
    return f"That is {money(abs(change), currency)} {more} than on {short_day(before.date)}."


def _before(history: Sequence[Point], days: int) -> Point | None:
    """The last point at least this many days before the newest one."""
    if not history:
        return None
    limit = history[-1].date - timedelta(days=days)
    return next((point for point in reversed(history) if point.date <= limit), None)


def _latest_month(connection: sqlite3.Connection) -> dict[str, object] | None:
    months = available_months(connection)
    if not months:
        return None
    month = months[-1]
    report, basis = budget_report(connection, [month]), salary_basis(connection, month)
    comparison = compare_with_usual(connection, month)
    return {
        "month": month,
        "currency": report.currency,
        "title": finding(comparison, report.currency).title if comparison else "",
        "pots": pots(report, basis) if basis else [],
    }


def _spending(connection: sqlite3.Connection) -> Chart | None:
    months = available_months(connection)[-12:]
    return spending_chart(months, [budget_report(connection, [month]) for month in months])


def _split(lines: Sequence[_Line]) -> list[tuple[str, int, float]]:
    """Name, amount and percent of each kind of money in the total, largest first.

    Accounts count as one kind, less what is owed on cards. A kind that is below zero has no part.
    """
    totals: dict[str, int] = {}
    for line in lines:
        if line.counts and line.value is not None:
            name = line.kind or "Accounts and cards"
            totals[name] = totals.get(name, 0) + line.value
    parts = [(name, amount) for name, amount in totals.items() if amount > 0]
    whole = sum(amount for _, amount in parts)
    parts.sort(key=lambda part: -part[1])
    return [(name, amount, amount / whole * 100) for name, amount in parts]


def _accounts(connection: sqlite3.Connection, base: str) -> list[_Line]:
    return [
        _Line(
            id=item.id,
            link=f"/account?id={item.id}",
            name=item.name,
            kind="",
            amount=item.amount,
            currency=item.currency,
            value=item.amount if item.currency == base else None,
            updated=item.updated,
        )
        for item in account_balances(connection)
    ]


def _holdings(connection: sqlite3.Connection) -> list[_Line]:
    """What the latest snapshot has, except accounts that statements already cover."""
    saved = snapshots(connection)
    if not saved:
        return []
    latest = saved[0]
    return [
        _Line(
            id=item.id,
            link=f"/investments/holding?id={item.id}",
            name=item.holding.label(),
            kind=item.holding.kind,
            risk=item.holding.risk or "",
            amount=latest.amounts[item.id],
            currency=item.holding.currency,
            value=latest.values[item.id],
            updated=latest.date,
            counts=item.holding.counts,
        )
        for item in holdings(connection)
        if item.id in latest.amounts and item.holding.account_id is None
    ]


def _total(lines: list[_Line], everything: bool) -> int:
    return sum(line.value or 0 for line in lines if everything or line.counts)
