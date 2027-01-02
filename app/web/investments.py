"""The investments pages: holdings, dated snapshots and how they progress."""

import sqlite3
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import Response

from app.classify import buckets as all_buckets
from app.database import PotwiseError
from app.investments import (
    EVERYDAY,
    KINDS,
    PENSION,
    RISKS,
    Change,
    Holding,
    SavedHolding,
    Snapshot,
    YearlyGoal,
    add_holding,
    change_holding,
    delete_holding,
    delete_snapshot,
    explain_change,
    holdings,
    progress,
    risk_split,
    risk_targets,
    save_snapshot,
    set_risk_targets,
    set_yearly_goal,
    snapshots,
    yearly_goal,
)
from app.ledger import account_balances
from app.reports import money_saved, report_currency, statement_dates, yearly_spending
from app.web.chart import line_chart
from app.web.common import Database, go, minor_units, render

router = APIRouter(prefix="/investments")


@router.get("")
def overview_page(request: Request, connection: Database, everything: bool = False) -> Response:
    held = holdings(connection)
    saved = snapshots(connection)
    counted = [item for item in held if everything or item.holding.counts]
    points = progress(held, saved, everything)
    goal = yearly_goal(connection)
    spending = yearly_spending(connection) if goal.from_spending else None
    needed = _needed_buckets(connection, goal)
    changes = _changes(connection, held, saved, {item.id for item in counted})
    latest = saved[0] if saved and points and saved[0].date == points[-1].date else None
    by_risk = _split(counted, latest, RISKS, lambda holding: holding.risk)
    return render(
        request,
        "investments.html",
        {
            "holdings": held,
            "snapshots": saved,
            "counted": {item.id for item in counted},
            "left_out": sum(not item.holding.counts for item in held),
            "everything": everything,
            "points": points,
            "goal": goal,
            "minimum": spending.needed(needed) if spending else goal.minimum,
            "needed": needed if spending else (),
            "changes": changes,
            "last_statement": (statement_dates(connection) or (None, None))[1],
            "currency": report_currency(connection),
            "today": date.today(),
            "chart": line_chart([(point.date, point.total) for point in points]),
            "splits": {
                "By type": _split(counted, latest, KINDS, lambda holding: holding.kind),
                "By risk": by_risk,
            },
            "risk": risk_split(by_risk, risk_targets(connection)),
        },
    )


@router.get("/yearly")
def yearly_page(request: Request, connection: Database) -> Response:
    goal = yearly_goal(connection)
    return render(
        request,
        "yearly.html",
        {
            "goal": goal,
            "needed": _needed_buckets(connection, goal),
            "buckets": _spending_buckets(connection),
            "spending": yearly_spending(connection),
            "currency": report_currency(connection),
        },
    )


@router.post("/yearly")
def save_yearly(
    connection: Database,
    percent: Annotated[str, Form()],
    source: Annotated[str, Form()],
    minimum: Annotated[str, Form()] = "",
    buckets: Annotated[list[str] | None, Form()] = None,
) -> Response:
    goal = YearlyGoal(
        _number(percent),
        minor_units(minimum) if minimum.strip() else None,
        source == "spending",
        tuple(buckets or ()),
    )
    set_yearly_goal(connection, goal)
    return go("/investments")


@router.get("/risk")
def risk_page(request: Request, connection: Database) -> Response:
    context = {"risks": RISKS[::-1], "targets": risk_targets(connection)}
    return render(request, "risk.html", context)


@router.post("/risk")
def save_risk(
    connection: Database,
    low: Annotated[str, Form()] = "",
    medium: Annotated[str, Form()] = "",
    high: Annotated[str, Form()] = "",
) -> Response:
    typed = zip(RISKS, (low, medium, high), strict=True)
    set_risk_targets(connection, {risk: _percent(text) for risk, text in typed if text.strip()})
    return go("/investments")


@router.get("/holding")
def holding_page(request: Request, connection: Database, id: int | None = None) -> Response:
    saved = next((item for item in holdings(connection) if item.id == id), None)
    if id is not None and saved is None:
        raise HTTPException(404, "There is no such holding.")
    return render(
        request,
        "holding.html",
        {
            "saved": saved,
            "kinds": KINDS,
            "risks": RISKS,
            "currency": report_currency(connection),
            "accounts": account_balances(connection),
            "is_used": any(id in item.amounts for item in snapshots(connection)),
        },
    )


@router.post("/holding")
def save_holding(
    connection: Database,
    company: Annotated[str, Form()],
    kind: Annotated[str, Form()],
    currency: Annotated[str, Form()],
    id: Annotated[int | None, Form()] = None,
    risk: Annotated[str, Form()] = "",
    name: Annotated[str, Form()] = "",
    aer: Annotated[str, Form()] = "",
    starts: Annotated[str, Form()] = "",
    ends: Annotated[str, Form()] = "",
    note: Annotated[str, Form()] = "",
    counts: Annotated[bool | None, Form()] = None,
    account_id: Annotated[str, Form()] = "",
) -> Response:
    holding = Holding(
        company=company,
        kind=kind,
        currency=currency,
        risk=risk or None,
        name=name,
        aer=_number(aer.replace("%", "")) if aer.strip() else None,
        starts=_day(starts) if starts else None,
        ends=_day(ends) if ends else None,
        note=note,
        counts=kind != PENSION if counts is None else counts,
        account_id=int(account_id) if account_id.isdecimal() else None,
    )
    if id is None:
        add_holding(connection, holding)
    else:
        change_holding(connection, id, holding)
    return go("/investments")


@router.post("/holding/delete")
def remove_holding(connection: Database, id: Annotated[int, Form()]) -> Response:
    delete_holding(connection, id)
    return go("/investments")


@router.get("/snapshot")
def snapshot_page(request: Request, connection: Database, day: date | None = None) -> Response:
    """A new snapshot starts from the last one's amounts, so only changes need typing."""
    held = holdings(connection)
    if not held:
        return go("/investments/holding")
    saved = snapshots(connection)
    editing = next((item for item in saved if item.date == day), None)
    if day and editing is None:
        raise HTTPException(404, "There is no snapshot for that day.")
    start = editing or (saved[0] if saved else None)
    base = report_currency(connection)
    return render(
        request,
        "snapshot.html",
        {
            "holdings": held,
            "editing": editing,
            "start": start,
            "currency": base,
            "everyday": EVERYDAY,
            "foreign": sorted({item.holding.currency for item in held} - {base}),
            "today": date.today(),
        },
    )


@router.post("/snapshot")
async def store_snapshot(request: Request, connection: Database) -> Response:
    form = {key: str(value).strip() for key, value in (await request.form()).items()}
    held = holdings(connection)
    amounts = {
        item.id: minor_units(text) for item in held if (text := form.get(f"amount_{item.id}"))
    }
    added = {
        item.id: amount
        for item in held
        if (text := form.get(f"added_{item.id}")) and (amount := minor_units(text))
    }
    rates = {
        currency: _number(text)
        for currency in {item.holding.currency for item in held}
        if (text := form.get(f"rate_{currency}"))
    }
    replaces = form.get("replaces")
    save_snapshot(
        connection,
        _day(form.get("day", "")),
        amounts,
        rates,
        report_currency(connection),
        _day(replaces) if replaces else None,
        added,
    )
    return go("/investments")


@router.post("/snapshot/delete")
def remove_snapshot(connection: Database, day: Annotated[date, Form()]) -> Response:
    delete_snapshot(connection, day)
    return go("/investments")


@dataclass(frozen=True, slots=True)
class _Explained:
    change: Change
    unsorted_count: int

    def is_uncertain(self, last_statement: date) -> bool:
        """Whether some of the growth may really be money the user moved."""
        return bool(self.change.new or self.unsorted_count or last_statement < self.change.until)


def _changes(
    connection: sqlite3.Connection,
    held: list[SavedHolding],
    saved: list[Snapshot],
    counted: Collection[int],
) -> list[_Explained]:
    """Each change the statements can explain, newest first.

    That needs statements from the whole time since the snapshot before. They may stop a
    little short of the newest snapshot, which the page then points out.
    """
    dates = statement_dates(connection)
    explained = []
    for after, before in zip(saved, saved[1:], strict=False):
        if dates and dates[0] <= before.date < dates[1]:
            money = money_saved(connection, before.date, after.date)
            change = explain_change(before, after, held, counted, money.amount)
            explained.append(_Explained(change, money.unsorted_count))
    return explained


def _spending_buckets(connection: sqlite3.Connection) -> list[str]:
    return [bucket.name for bucket in all_buckets(connection) if bucket.kind == "spending"]


def _needed_buckets(connection: sqlite3.Connection, goal: YearlyGoal) -> tuple[str, ...]:
    """What the user chose, or the first spending bucket, which is essentials by default."""
    return goal.buckets or tuple(_spending_buckets(connection)[:1])


def _split(
    held: list[SavedHolding],
    snapshot: Snapshot | None,
    names: Sequence[str],
    group: Callable[[Holding], str | None],
) -> dict[str, int]:
    """Values added up by group, in the order of the names; ungrouped holdings are skipped."""
    totals: dict[str, int] = {}
    for item in held if snapshot else []:
        if snapshot and item.id in snapshot.values and (name := group(item.holding)):
            totals[name] = totals.get(name, 0) + snapshot.values[item.id]
    return {name: totals[name] for name in names if name in totals}


def _number(text: str) -> Decimal:
    try:
        number = Decimal(text.strip())
    except InvalidOperation as error:
        raise PotwiseError(f"{text!r} is not a number") from error
    if not number.is_finite():
        raise PotwiseError(f"{text!r} is not a number")
    return number


def _percent(text: str) -> int:
    number = _number(text)
    if number != int(number):
        raise PotwiseError(f"{text!r} is not a whole number")
    return int(number)


def _day(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError as error:
        raise PotwiseError(f"{text!r} is not a date") from error
