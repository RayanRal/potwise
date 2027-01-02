import sqlite3
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import replace
from datetime import date, timedelta
from math import inf
from statistics import median
from typing import Annotated
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import PlainTextResponse, Response

from app.classify import (
    Category,
    Rule,
    add_category,
    buckets,
    categories,
    choose,
    choose_for_similar,
    delete_rule,
    join_back,
    parts,
    review_queue,
    rules,
    set_target,
    split_off,
    suggest_pattern,
    undo_choice,
)
from app.database import PotwiseError
from app.planning import (
    PlannedPayment,
    add_payment,
    add_recurring,
    add_regular,
    expected_payments,
    payments,
    regular_payments,
    remove_payment,
    remove_recurring,
)
from app.reports import (
    BudgetReport,
    SalaryBasis,
    available_months,
    budget_report,
    compare_with_usual,
    report_currency,
    salary_basis,
)
from app.taxes import CAN_SPREAD, SPREAD_IDS, clear_period, set_period
from app.web.chart import spending_chart
from app.web.common import Database, go, here, local_path, minor_units, render
from app.web.findings import finding
from app.web.pots import pots
from app.web.shops import shop_name

router = APIRouter()
_MATTERS = 100_00
"""Smaller increases than this, in pence or cents, are not pointed out."""
_TRANSFERS = "SELECT out_id FROM transfers UNION SELECT in_id FROM transfers"


async def only_from_this_site(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    origin = request.headers.get("origin")
    if request.method != "GET" and origin and urlsplit(origin).netloc != request.url.netloc:
        return PlainTextResponse("This request came from another site.", status_code=403)
    return await call_next(request)


def show_error(request: Request, error: Exception) -> Response:
    return render(request, "error.html", {"message": str(error)}, status_code=400)


@router.get("/month")
def month_page(
    request: Request, connection: Database, month: str = "", one_offs: bool = False
) -> Response:
    imported = available_months(connection)
    if not imported:
        return render(request, "empty.html", {})
    month = month or imported[-1]
    months = available_months(connection, include_planned=True)
    if month not in months:
        raise HTTPException(404, "There is nothing in that month.")
    place = months.index(month)
    report, basis = budget_report(connection, [month], one_offs), salary_basis(connection, month)
    comparison = compare_with_usual(connection, month, one_offs)
    planned = payments(connection)
    monthly = [
        item
        for item in expected_payments(connection, report.currency, month)
        if f"{item.date:%Y-%m}" == month
    ]
    can_plan = month >= imported[-1]
    return render(
        request,
        "month.html",
        {
            "month": month,
            "previous": months[place - 1] if place else None,
            "next": months[place + 1] if place + 1 < len(months) else None,
            "one_offs": one_offs,
            "report": report,
            "basis": basis,
            "pots": pots(report, basis) if basis else [],
            "comparison": comparison,
            "finding": finding(comparison, report.currency) if comparison else None,
            "payments": [item for item in planned if f"{item.payment.date:%Y-%m}" == month],
            "elsewhere": [item for item in planned if f"{item.payment.date:%Y-%m}" != month],
            "due": [item for item in monthly if item.is_due()],
            "paid": [item for item in monthly if item.paid],
            "missed": [item for item in monthly if item.is_missed],
            "regular": regular_payments(connection, report.currency) if can_plan else [],
            "can_plan": can_plan,
            "today": date.today(),
            "categories": _spending_categories(connection),
        },
    )


@router.get("/year")
def year_page(
    request: Request, connection: Database, year: str = "", one_offs: bool = False
) -> Response:
    available = available_months(connection)
    if not available:
        return render(request, "empty.html", {})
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
    return render(
        request,
        "year.html",
        {
            "year": year,
            "years": years,
            "months": months,
            "one_offs": one_offs,
            "reports": reports,
            "amounts": amounts,
            "limits": _high_limits(reports, amounts),
            "total": budget_report(connection, months, one_offs),
            "chart": spending_chart(months, reports),
        },
    )


def _high_limits(
    reports: Sequence[BudgetReport], amounts: Sequence[dict[str, int]]
) -> dict[str, float]:
    """From which amount a month stands out, for each bucket and category of a year.

    That is half as much again as the middle month, and enough money to matter.
    """
    rows = [
        {bucket.name: bucket.amount for bucket in report.buckets} | lines
        for report, lines in zip(reports, amounts, strict=True)
    ]
    limits = {}
    for name in {name for row in rows for name in row}:
        middle = median(row.get(name, 0) for row in rows)
        limits[name] = middle + max(middle / 2, _MATTERS) if len(rows) >= 3 else inf
    return limits


@router.get("/transactions")
def transactions_page(
    request: Request,
    connection: Database,
    month: str = "",
    year: str = "",
    category: str = "",
    text: str = "",
) -> Response:
    """Everything in one month or one year."""
    if not month and not year:
        return go("/month")
    first, last = (month, month) if month else (f"{year}-01", f"{year}-12")
    try:
        date.fromisoformat(f"{first}-01")
    except ValueError as error:
        raise HTTPException(404, "There is no such month or year.") from error
    rows = connection.execute(
        "SELECT t.*, a.name AS account, a.currency, c.name AS category, k.one_off, "  # noqa: S608
        f"t.id IN ({_TRANSFERS}) AS is_transfer, v.first_month, v.last_month "
        "FROM transactions t JOIN accounts a ON a.id = t.account_id "
        "LEFT JOIN classifications k ON k.transaction_id = t.id "
        "LEFT JOIN categories c ON c.id = k.category_id "
        f"LEFT JOIN covered_periods v ON v.transaction_id = t.id AND t.id IN ({SPREAD_IDS}) "
        # A category's list also has what is only partly counted in this period.
        "WHERE (substr(t.date, 1, 7) BETWEEN :first AND :last "
        "OR (:category != '' AND v.first_month <= :last AND v.last_month >= :first)) "
        f"AND (:category = '' OR ((c.name = :category OR t.id IN "
        "(SELECT s.transaction_id FROM split_parts s JOIN categories d ON d.id = s.category_id "
        f"WHERE d.name = :category)) AND t.id NOT IN ({_TRANSFERS}))) "
        "AND (:text = '' OR instr(lower(t.description || ' ' || t.details), lower(:text))) "
        "ORDER BY t.date DESC, t.id",
        {"first": first, "last": last, "category": category, "text": text.strip()},
    ).fetchall()
    return render(
        request,
        "transactions.html",
        {
            "rows": rows,
            "parts": parts(connection),
            "categories": _grouped_categories(connection),
            "month": month,
            "year": year,
            "category": category,
            "text": text,
            "here": here(request),
        },
    )


@router.get("/transactions/{transaction_id}")
def transaction_page(
    request: Request, connection: Database, transaction_id: int, back: str = "/month"
) -> Response:
    row = connection.execute(
        "SELECT t.*, a.name AS account, a.currency, c.name AS category, k.one_off, "  # noqa: S608
        "c.is_salary, "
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
    return render(
        request,
        "transaction.html",
        {
            "row": row,
            "parts": parts(connection).get(transaction_id, []),
            "usual": _salary_before(connection, row["date"]) if row["is_salary"] else None,
            "pattern": suggest_pattern(row["description"]),
            "categories": _grouped_categories(connection),
            "back": local_path(back),
        },
    )


def _salary_before(connection: sqlite3.Connection, day: str) -> SalaryBasis | None:
    month = date.fromisoformat(day).replace(day=1) - timedelta(days=1)
    return salary_basis(connection, f"{month:%Y-%m}")


@router.post("/split")
def save_part(
    connection: Database,
    transaction_id: Annotated[int, Form()],
    category: Annotated[str, Form()],
    amount: Annotated[str, Form()],
    back: Annotated[str, Form()] = "/month",
) -> Response:
    split_off(connection, transaction_id, category, minor_units(amount))
    return go(f"/transactions/{transaction_id}?{urlencode({'back': local_path(back)})}")


@router.post("/split/undo")
def remove_part(
    connection: Database,
    transaction_id: Annotated[int, Form()],
    category: Annotated[str, Form()],
    back: Annotated[str, Form()] = "/month",
) -> Response:
    join_back(connection, transaction_id, category)
    return go(f"/transactions/{transaction_id}?{urlencode({'back': local_path(back)})}")


@router.post("/period")
def save_period(
    connection: Database,
    transaction_id: Annotated[int, Form()],
    first_month: Annotated[str, Form()] = "",
    last_month: Annotated[str, Form()] = "",
    back: Annotated[str, Form()] = "/month",
) -> Response:
    if first_month or last_month:
        set_period(connection, transaction_id, first_month.strip(), last_month.strip())
    else:
        clear_period(connection, transaction_id)
    return go(back)


@router.get("/review")
def review_page(request: Request, connection: Database) -> Response:
    return render(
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
    return go(back)


@router.post("/undo")
def undo(
    connection: Database,
    transaction_id: Annotated[int, Form()],
    back: Annotated[str, Form()] = "/month",
) -> Response:
    undo_choice(connection, transaction_id)
    return go(back)


@router.post("/upcoming")
def save_payment(
    connection: Database,
    name: Annotated[str, Form()],
    amount: Annotated[str, Form()],
    day: Annotated[date, Form()],
    category: Annotated[str, Form()],
    repeats: Annotated[bool, Form()] = False,
    words: Annotated[str, Form()] = "",
) -> Response:
    payment = PlannedPayment(day, name, category, minor_units(amount))
    if repeats:
        add_recurring(connection, payment, words)
    else:
        add_payment(connection, payment)
    return go(f"/month?month={day:%Y-%m}#upcoming")


@router.post("/upcoming/regular")
def save_regular(
    connection: Database,
    words: Annotated[list[str] | None, Form()] = None,
    month: Annotated[str, Form()] = "",
) -> Response:
    found = regular_payments(connection, report_currency(connection))
    add_regular(
        connection,
        [replace(item, name=shop_name(item.name)) for item in found if item.words in (words or ())],
    )
    return go(f"/month?{urlencode({'month': month})}#upcoming")


@router.post("/upcoming/stop")
def stop_recurring(
    connection: Database,
    recurring_id: Annotated[int, Form()],
    month: Annotated[str, Form()] = "",
) -> Response:
    remove_recurring(connection, recurring_id)
    return _back_to_month(connection, month)


@router.post("/upcoming/remove")
def delete_payment(
    connection: Database,
    payment_id: Annotated[int, Form()],
    month: Annotated[str, Form()] = "",
) -> Response:
    remove_payment(connection, payment_id)
    return _back_to_month(connection, month)


def _back_to_month(connection: sqlite3.Connection, month: str) -> Response:
    if month not in available_months(connection, include_planned=True):
        return go("/month#upcoming")  # the payment was all there was in that month
    return go(f"/month?{urlencode({'month': month})}#upcoming")


@router.get("/settings")
def settings_page(request: Request, connection: Database) -> Response:
    return render(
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
    return go("/settings")


@router.post("/settings/categories")
def save_category(
    connection: Database,
    name: Annotated[str, Form()],
    bucket: Annotated[str, Form()],
    is_salary: Annotated[bool, Form()] = False,
) -> Response:
    add_category(connection, Category(name, bucket, is_salary))
    return go("/settings")


@router.post("/settings/rules/delete")
def remove_rule(connection: Database, rule_id: Annotated[int, Form()]) -> Response:
    delete_rule(connection, rule_id)
    return go("/settings?rules=open#rules")


def _spending_categories(connection: sqlite3.Connection) -> dict[str, list[Category]]:
    spending = {bucket.name for bucket in buckets(connection) if bucket.kind == "spending"}
    grouped = _grouped_categories(connection)
    return {name: items for name, items in grouped.items() if name in spending}


def _grouped_categories(connection: sqlite3.Connection) -> dict[str, list[Category]]:
    grouped: dict[str, list[Category]] = {bucket.name: [] for bucket in buckets(connection)}
    for category in categories(connection):
        grouped[category.bucket].append(category)
    return grouped
