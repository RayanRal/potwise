"""The investments pages: holdings, dated snapshots and how they progress."""

from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import Response

from app.database import PotwiseError
from app.investments import (
    KINDS,
    RISKS,
    Holding,
    SavedHolding,
    Snapshot,
    add_holding,
    change_holding,
    delete_holding,
    delete_snapshot,
    holdings,
    save_snapshot,
    snapshots,
)
from app.reports import report_currency
from app.web.chart import Chart, stacked_chart
from app.web.common import Database, go, minor_units, render

router = APIRouter(prefix="/investments")

_MOST_COLUMNS = 18


@router.get("")
def overview_page(request: Request, connection: Database) -> Response:
    held = holdings(connection)
    saved = snapshots(connection)
    latest = saved[0] if saved else None
    return render(
        request,
        "investments.html",
        {
            "holdings": held,
            "snapshots": saved,
            "currency": report_currency(connection),
            "today": date.today(),
            "chart": _progress_chart(held, saved),
            "risks": _by_risk(held, latest) if latest else {},
        },
    )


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
    )
    return go("/investments")


@router.post("/snapshot/delete")
def remove_snapshot(connection: Database, day: Annotated[date, Form()]) -> Response:
    delete_snapshot(connection, day)
    return go("/investments")


def _progress_chart(held: list[SavedHolding], saved: list[Snapshot]) -> Chart | None:
    shown = saved[:_MOST_COLUMNS][::-1]
    stacks = []
    for snapshot in shown:
        totals = dict.fromkeys(KINDS, 0)
        for item in held:
            totals[item.holding.kind] += snapshot.values.get(item.id, 0)
        stacks.append(list(totals.items()))
    names = [(item.date.isoformat(), item.date.strftime("%b %y")) for item in shown]
    return stacked_chart(names, stacks)


def _by_risk(held: list[SavedHolding], snapshot: Snapshot) -> dict[str, int]:
    totals = dict.fromkeys((*RISKS, "Not set"), 0)
    for item in held:
        totals[item.holding.risk or "Not set"] += snapshot.values.get(item.id, 0)
    return {risk: amount for risk, amount in totals.items() if amount}


def _number(text: str) -> Decimal:
    try:
        number = Decimal(text.strip())
    except InvalidOperation as error:
        raise PotwiseError(f"{text!r} is not a number") from error
    if not number.is_finite():
        raise PotwiseError(f"{text!r} is not a number")
    return number


def _day(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError as error:
        raise PotwiseError(f"{text!r} is not a date") from error
