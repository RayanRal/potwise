"""The start page: what is in every account and holding now."""

import sqlite3
from dataclasses import dataclass
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import Response

from app.investments import holdings, snapshots
from app.ledger import account_balances, set_balance
from app.reports import report_currency
from app.web.common import Database, go, minor_units, render

router = APIRouter()


@dataclass(frozen=True, slots=True)
class _Line:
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


@router.get("/")
def overview_page(request: Request, connection: Database) -> Response:
    base = report_currency(connection)
    accounts = _accounts(connection, base)
    held = _holdings(connection)
    if not accounts and not held:
        return render(request, "empty.html", {})
    groups = {"Accounts and cards": accounts, "Investments and savings": held}
    lines = accounts + held
    return render(
        request,
        "overview.html",
        {
            "groups": {
                title: (items, _total(items, everything=False)) for title, items in groups.items()
            },
            "total": _total(lines, everything=False),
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


def _accounts(connection: sqlite3.Connection, base: str) -> list[_Line]:
    return [
        _Line(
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
            link=f"/investments/holding?id={item.id}",
            name=item.holding.label(),
            kind=item.holding.kind,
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
