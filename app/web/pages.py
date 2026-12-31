import sqlite3
from collections.abc import Awaitable, Callable, Iterator
from datetime import date
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from app.classify import (
    Category,
    Rule,
    add_category,
    buckets,
    categories,
    choose,
    choose_for_similar,
    delete_rule,
    ensure_defaults,
    review_queue,
    rules,
    set_target,
    suggest_pattern,
    undo_choice,
)
from app.database import PotwiseError, open_database
from app.importers.base import StatementError, parse_amount
from app.planning import PlannedPayment, add_payment, payments, remove_payment
from app.reports import available_months, budget_report, report_currency, salary_basis
from app.taxes import CAN_SPREAD, SPREAD_IDS, clear_period, set_period
from app.web.chart import spending_chart

router = APIRouter()
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")

_SYMBOLS = {"GBP": "£", "EUR": "€", "USD": "$"}
_TRANSFERS = "SELECT out_id FROM transfers UNION SELECT in_id FROM transfers"


def money(minor: int, currency: str = "GBP", pence: bool = False) -> str:
    symbol = _SYMBOLS.get(currency, f"{currency} ")
    sign = "−" if minor < 0 and (pence or round(minor / 100)) else ""
    return f"{sign}{symbol}{abs(minor) / 100:,.{2 if pence else 0}f}"


def month_name(month: str, style: str = "%B %Y") -> str:
    return date.fromisoformat(f"{month}-01").strftime(style)


templates.env.filters["money"] = money
templates.env.filters["month"] = month_name
templates.env.globals["query"] = lambda **values: urlencode(
    {key: value for key, value in values.items() if value}
)


def database() -> Iterator[sqlite3.Connection]:
    connection = open_database()
    try:
        ensure_defaults(connection)
        yield connection
    finally:
        connection.close()


Database = Annotated[sqlite3.Connection, Depends(database)]


async def only_from_this_site(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    origin = request.headers.get("origin")
    if request.method != "GET" and origin and urlsplit(origin).netloc != request.url.netloc:
        return PlainTextResponse("This request came from another site.", status_code=403)
    return await call_next(request)


def show_error(request: Request, error: Exception) -> Response:
    return _page(request, "error.html", {"message": str(error)}, status_code=400)


@router.get("/")
def month_page(
    request: Request, connection: Database, month: str = "", one_offs: bool = False
) -> Response:
    imported = available_months(connection)
    if not imported:
        return _page(request, "empty.html", {})
    month = month or imported[-1]
    months = available_months(connection, include_planned=True)
    if month not in months:
        raise HTTPException(404, "There is nothing in that month.")
    place = months.index(month)
    return _page(
        request,
        "month.html",
        {
            "month": month,
            "previous": months[place - 1] if place else None,
            "next": months[place + 1] if place + 1 < len(months) else None,
            "one_offs": one_offs,
            "report": budget_report(connection, [month], one_offs),
            "basis": salary_basis(connection, month),
            "payments": payments(connection, month),
        },
    )


@router.get("/year")
def year_page(
    request: Request, connection: Database, year: str = "", one_offs: bool = False
) -> Response:
    available = available_months(connection)
    if not available:
        return _page(request, "empty.html", {})
    years = sorted({month[:4] for month in available})
    year = year or years[-1]
    months = [month for month in available if month.startswith(f"{year}-")]
    if not months:
        raise HTTPException(404, "There are no transactions in that year.")
    reports = [budget_report(connection, [month], one_offs) for month in months]
    amounts = [
        {line.name: line.amount for bucket in report.buckets for line in bucket.categories}
        for report in reports
    ]
    return _page(
        request,
        "year.html",
        {
            "year": year,
            "years": years,
            "months": months,
            "one_offs": one_offs,
            "reports": reports,
            "amounts": amounts,
            "total": budget_report(connection, months, one_offs),
            "chart": spending_chart(months, reports),
        },
    )


@router.get("/transactions")
def transactions_page(
    request: Request, connection: Database, month: str = "", category: str = "", text: str = ""
) -> Response:
    rows = connection.execute(
        "SELECT t.*, a.name AS account, a.currency, c.name AS category, k.one_off, "  # noqa: S608
        f"t.id IN ({_TRANSFERS}) AS is_transfer, v.first_month, v.last_month "
        "FROM transactions t JOIN accounts a ON a.id = t.account_id "
        "LEFT JOIN classifications k ON k.transaction_id = t.id "
        "LEFT JOIN categories c ON c.id = k.category_id "
        f"LEFT JOIN covered_periods v ON v.transaction_id = t.id AND t.id IN ({SPREAD_IDS}) "
        # A category's list for a month also has what is only partly counted in that month.
        "WHERE (:month = '' OR substr(t.date, 1, 7) = :month "
        "OR (:category != '' AND :month BETWEEN v.first_month AND v.last_month)) "
        f"AND (:category = '' OR (c.name = :category AND t.id NOT IN ({_TRANSFERS}))) "
        "AND (:text = '' OR instr(lower(t.description || ' ' || t.details), lower(:text))) "
        "ORDER BY t.date DESC, t.id",
        {"month": month, "category": category, "text": text.strip()},
    ).fetchall()
    return _page(
        request,
        "transactions.html",
        {
            "rows": rows,
            "months": available_months(connection),
            "categories": _grouped_categories(connection),
            "month": month,
            "category": category,
            "text": text,
            "here": _here(request),
        },
    )


@router.get("/transactions/{transaction_id}")
def transaction_page(
    request: Request, connection: Database, transaction_id: int, back: str = "/transactions"
) -> Response:
    row = connection.execute(
        "SELECT t.*, a.name AS account, a.currency, c.name AS category, k.one_off, "  # noqa: S608
        "k.transaction_id IS NOT NULL AND k.rule_id IS NULL AS chosen, r.pattern AS rule, "
        f"t.id IN ({_TRANSFERS}) AS is_transfer, coalesce({CAN_SPREAD}, 0) AS can_spread, "
        "v.first_month, v.last_month "
        "FROM transactions t JOIN accounts a ON a.id = t.account_id "
        "LEFT JOIN classifications k ON k.transaction_id = t.id "
        "LEFT JOIN categories c ON c.id = k.category_id LEFT JOIN buckets b ON b.id = c.bucket_id "
        "LEFT JOIN rules r ON r.id = k.rule_id "
        "LEFT JOIN covered_periods v ON v.transaction_id = t.id "
        "WHERE t.id = ?",
        (transaction_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "There is no such transaction.")
    return _page(
        request,
        "transaction.html",
        {
            "row": row,
            "pattern": suggest_pattern(row["description"]),
            "categories": _grouped_categories(connection),
            "back": _local(back),
        },
    )


@router.post("/period")
def save_period(
    connection: Database,
    transaction_id: Annotated[int, Form()],
    first_month: Annotated[str, Form()] = "",
    last_month: Annotated[str, Form()] = "",
    back: Annotated[str, Form()] = "/transactions",
) -> Response:
    if first_month or last_month:
        set_period(connection, transaction_id, first_month.strip(), last_month.strip())
    else:
        clear_period(connection, transaction_id)
    return _go(back)


@router.get("/review")
def review_page(request: Request, connection: Database) -> Response:
    return _page(
        request,
        "review.html",
        {
            "queue": review_queue(connection),
            "categories": _grouped_categories(connection),
            "here": "/review",
        },
    )


@router.post("/choose")
def save_choice(
    connection: Database,
    transaction_ids: Annotated[list[int], Form()],
    category: Annotated[str, Form()],
    apply_to: Annotated[str, Form()],
    pattern: Annotated[str, Form()] = "",
    one_off: Annotated[bool, Form()] = False,
    back: Annotated[str, Form()] = "/review",
) -> Response:
    if apply_to == "similar":
        rule = Rule(" ".join(pattern.split()), category, one_off=one_off)
        choose_for_similar(connection, transaction_ids, rule)
    else:
        choose(connection, transaction_ids, category, one_off)
    return _go(back)


@router.post("/undo")
def undo(
    connection: Database,
    transaction_id: Annotated[int, Form()],
    back: Annotated[str, Form()] = "/transactions",
) -> Response:
    undo_choice(connection, transaction_id)
    return _go(back)


@router.get("/upcoming")
def upcoming_page(request: Request, connection: Database) -> Response:
    spending = {bucket.name for bucket in buckets(connection) if bucket.kind == "spending"}
    return _page(
        request,
        "upcoming.html",
        {
            "payments": payments(connection),
            "currency": report_currency(connection),
            "today": date.today(),
            "categories": {
                name: items
                for name, items in _grouped_categories(connection).items()
                if name in spending
            },
        },
    )


@router.post("/upcoming")
def save_payment(
    connection: Database,
    name: Annotated[str, Form()],
    amount: Annotated[str, Form()],
    day: Annotated[date, Form()],
    category: Annotated[str, Form()],
) -> Response:
    add_payment(connection, PlannedPayment(day, name, category, _minor(amount)))
    return _go("/upcoming")


@router.post("/upcoming/remove")
def delete_payment(connection: Database, payment_id: Annotated[int, Form()]) -> Response:
    remove_payment(connection, payment_id)
    return _go("/upcoming")


@router.get("/settings")
def settings_page(request: Request, connection: Database) -> Response:
    return _page(
        request,
        "settings.html",
        {
            "buckets": buckets(connection),
            "categories": _grouped_categories(connection),
            "rules": rules(connection),
        },
    )


@router.post("/settings/targets")
async def save_targets(request: Request, connection: Database) -> Response:
    form = await request.form()
    for bucket in buckets(connection):
        if bucket.name in form:
            value = str(form[bucket.name]).strip()
            if value and not value.isdecimal():
                raise PotwiseError(f"{value!r} is not a whole percentage")
            set_target(connection, bucket.name, int(value) if value else None)
    return _go("/settings")


@router.post("/settings/categories")
def save_category(
    connection: Database,
    name: Annotated[str, Form()],
    bucket: Annotated[str, Form()],
    is_salary: Annotated[bool, Form()] = False,
) -> Response:
    add_category(connection, Category(name, bucket, is_salary))
    return _go("/settings")


@router.post("/settings/rules/delete")
def remove_rule(connection: Database, rule_id: Annotated[int, Form()]) -> Response:
    delete_rule(connection, rule_id)
    return _go("/settings#rules")


def _page(
    request: Request, template: str, context: dict[str, Any], status_code: int = 200
) -> HTMLResponse:
    return templates.TemplateResponse(request, template, context, status_code=status_code)


def _grouped_categories(connection: sqlite3.Connection) -> dict[str, list[Category]]:
    grouped: dict[str, list[Category]] = {bucket.name: [] for bucket in buckets(connection)}
    for category in categories(connection):
        grouped[category.bucket].append(category)
    return grouped


def _minor(text: str) -> int:
    try:
        amount = parse_amount(text) * 100
    except StatementError as error:
        raise PotwiseError(str(error)) from error
    if amount != int(amount):
        raise PotwiseError(f"{text!r} has more than two decimal places")
    return int(amount)


def _here(request: Request) -> str:
    return f"{request.url.path}?{request.url.query}" if request.url.query else request.url.path


def _local(path: str) -> str:
    """Only ever send the browser to one of this app's own pages."""
    return path if path.startswith("/") and not path.startswith(("//", "/\\")) else "/"


def _go(path: str) -> Response:
    return RedirectResponse(_local(path), status_code=303)
