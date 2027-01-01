"""What all pages share: templates, the database connection and small helpers."""

import sqlite3
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import urlencode

from fastapi import Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from app.classify import ensure_defaults, review_count
from app.database import PotwiseError, open_database
from app.importers.base import StatementError, parse_amount
from app.web.shops import shop_name

templates = Jinja2Templates(directory=Path(__file__).parent / "templates")

_SYMBOLS = {"GBP": "£", "EUR": "€", "USD": "$"}


def money(minor: int, currency: str = "GBP", pence: bool = False) -> str:
    symbol = _SYMBOLS.get(currency, f"{currency} ")
    sign = "−" if minor < 0 and (pence or round(minor / 100)) else ""
    return f"{sign}{symbol}{abs(minor) / 100:,.{2 if pence else 0}f}"


def signed_money(minor: int, currency: str = "GBP") -> str:
    text = money(minor, currency)
    return f"+{text}" if round(minor / 100) > 0 else text


def month_name(month: str, style: str = "%B %Y") -> str:
    return date.fromisoformat(f"{month}-01").strftime(style)


def short_day(day: date | str) -> str:
    """Such as "3 Dec", with the year unless it is this one."""
    if isinstance(day, str):
        day = date.fromisoformat(day)
    return f"{day.day} {day:%b}" if day.year == date.today().year else f"{day.day} {day:%b %Y}"


def static_file(name: str) -> str:
    """Its address, which changes with the file so that browsers never show an old copy."""
    changed = (Path(__file__).parent / "static" / name).stat().st_mtime_ns
    return f"/static/{name}?v={changed}"


templates.env.globals["static"] = static_file
templates.env.filters["day"] = short_day
templates.env.filters["shop"] = shop_name
templates.env.filters["money"] = money
templates.env.filters["signed"] = signed_money
templates.env.filters["month"] = month_name
templates.env.globals["query"] = lambda **values: urlencode(
    {key: value for key, value in values.items() if value}
)


def database(request: Request) -> Iterator[sqlite3.Connection]:
    connection = open_database()
    try:
        ensure_defaults(connection)
        request.state.connection = connection
        yield connection
    finally:
        connection.close()


Database = Annotated[sqlite3.Connection, Depends(database)]


def render(
    request: Request, template: str, context: dict[str, Any], status_code: int = 200
) -> HTMLResponse:
    connection = getattr(request.state, "connection", None)
    if connection is not None and status_code == 200:  # after an error it is already closed
        context = context | {"to_review": review_count(connection)}
    return templates.TemplateResponse(request, template, context, status_code=status_code)


def minor_units(text: str) -> int:
    try:
        amount = parse_amount(text) * 100
    except StatementError as error:
        raise PotwiseError(str(error)) from error
    if amount != int(amount):
        raise PotwiseError(f"{text!r} has more than two decimal places")
    return int(amount)


def here(request: Request) -> str:
    return f"{request.url.path}?{request.url.query}" if request.url.query else request.url.path


def local_path(path: str) -> str:
    """Only ever send the browser to one of this app's own pages."""
    return path if path.startswith("/") and not path.startswith(("//", "/\\")) else "/"


def go(path: str) -> Response:
    return RedirectResponse(local_path(path), status_code=303)
