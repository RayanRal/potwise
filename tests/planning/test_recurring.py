import sqlite3
from dataclasses import replace
from datetime import date

import pytest

from app.classify import Rule, add_rule
from app.database import PotwiseError
from app.planning import (
    Expected,
    PlannedPayment,
    add_recurring,
    add_regular,
    expected_payments,
    regular_payments,
    remove_recurring,
)
from app.reports import available_months, budget_report
from tests.conftest import Save

RENT = PlannedPayment(date(2026, 1, 1), "Rent", "Rent", 100000)


def expected(database: sqlite3.Connection, last_month: str) -> list[Expected]:
    return expected_payments(database, "GBP", last_month)


def planned(database: sqlite3.Connection, month: str) -> int:
    return sum(bucket.planned for bucket in budget_report(database, [month]).buckets)


def test_counts_until_the_statement_has_it(database: sqlite3.Connection, save: Save) -> None:
    add_recurring(database, RENT, "LANDLORD")
    assert planned(database, "2026-01") == 100000

    save(("2026-01-02", "-1000.00", "LANDLORD LTD"), ("2026-01-07", "-5.00", "Other"))

    assert planned(database, "2026-01") == 0
    assert planned(database, "2026-02") == 100000
    (january, february) = expected(database, "2026-02")
    assert january.paid and january.paid.date == date(2026, 1, 2)
    assert february.is_due() and not february.is_late
    assert available_months(database, include_planned=True) == ["2026-01", "2026-02"]


def test_a_payment_may_slip_into_the_next_month(database: sqlite3.Connection, save: Save) -> None:
    add_recurring(database, replace(RENT, date=date(2026, 1, 30)), "PHONE")
    save(
        ("2026-02-02", "-1000.00", "PHONE"),
        ("2026-02-27", "-1000.00", "PHONE"),
        ("2026-03-30", "-1000.00", "PHONE"),
    )

    found = expected(database, "2026-03")

    assert [item.date.day for item in found] == [30, 28, 30]
    assert [item.paid and item.paid.date.isoformat() for item in found] == [
        "2026-02-02",
        "2026-02-27",
        "2026-03-30",
    ]


def test_a_new_price_is_expected_from_then_on(database: sqlite3.Connection, save: Save) -> None:
    add_recurring(database, RENT, "LANDLORD")
    save(("2026-01-01", "-1100.00", "LANDLORD"), ("2026-01-03", "-30.00", "LANDLORD"))

    january, february = expected(database, "2026-02")

    assert january.paid and (january.amount, january.paid.amount) == (100000, 110000)
    assert february.amount == 110000


def test_one_transaction_pays_for_one_thing(database: sqlite3.Connection, save: Save) -> None:
    add_recurring(database, replace(RENT, name="Gas", amount=5000), "ENERGY")
    add_recurring(database, replace(RENT, name="Power", amount=6000), "ENERGY")
    save(("2026-01-01", "-60.00", "ENERGY"))

    gas, power = expected(database, "2026-01")

    assert gas.paid is None and power.paid


def test_stops_counting_once_it_is_clearly_not_coming(
    database: sqlite3.Connection, save: Save
) -> None:
    save(("2025-12-01", "-1000.00", "LANDLORD"))
    add_recurring(database, RENT, "LANDLORD")
    save(("2026-01-30", "-5.00", "Other"), account="Card")
    assert not expected(database, "2026-01")[0].is_late  # the other account says nothing

    save(("2026-01-05", "-5.00", "Other"))
    late = expected(database, "2026-01")[0]
    assert late.is_late and late.is_due()

    save(("2026-01-20", "-5.00", "Other"))
    assert expected(database, "2026-01")[0].is_missed
    assert planned(database, "2026-01") == 0


def test_needs_words_that_statements_use(database: sqlite3.Connection, save: Save) -> None:
    with pytest.raises(PotwiseError, match="no statement mentions"):
        add_recurring(database, RENT)

    save(("2025-12-01", "-1000.00", "MONTHLY RENT"))
    add_recurring(database, RENT)

    (january,) = expected(database, "2026-01")
    remove_recurring(database, january.recurring_id)
    assert expected(database, "2026-01") == []


def test_finds_monthly_payments_in_the_statements(database: sqlite3.Connection, save: Save) -> None:
    add_rule(database, Rule("LANDLORD", "Rent"))
    add_rule(database, Rule("CINEMA", "Shopping"))
    save(
        ("2026-01-01", "-1000.00", "LANDLORD"),
        ("2026-02-02", "-1000.00", "LANDLORD"),
        ("2026-03-02", "-1000.00", "LANDLORD"),
        ("2026-04-01", "-1050.00", "LANDLORD"),
        ("2026-01-10", "-10.00", "CINEMA"),
        ("2026-02-25", "-10.00", "CINEMA"),
        ("2026-03-26", "-30.00", "CINEMA"),
    )

    (rent,) = regular_payments(database, "GBP")

    assert (rent.words, rent.category, rent.amount) == ("LANDLORD", "Rent", 105000)
    add_regular(database, [rent])
    assert regular_payments(database, "GBP") == []
    april, may = expected(database, "2026-05")
    assert april.paid and may.is_due()
