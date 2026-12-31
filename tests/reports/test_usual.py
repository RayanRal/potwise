import sqlite3
from datetime import date

import pytest

from app.classify import choose
from app.reports import budget_report, compare_with_usual
from tests.conftest import Save


def groceries(*days: str, amount: str = "-50.00") -> list[tuple[str, str, str]]:
    return [(day, amount, "TESCO") for day in days]


def test_usual_is_the_middle_month_so_one_big_purchase_does_not_move_it(
    database: sqlite3.Connection, save: Save
) -> None:
    save(
        *groceries("2026-01-02", "2026-02-02", "2026-03-02", "2026-04-02"),
        ("2026-02-10", "-900.00", "ASOS"),
        ("2026-04-10", "-30.00", "ASOS"),
        ("2026-04-11", "-70.00", "ASOS"),
        ("2026-04-29", "20.00", "ASOS"),
    )

    found = compare_with_usual(database, "2026-04")

    assert found is not None and found.until is None
    assert found.months == ("2026-01", "2026-02", "2026-03")
    assert (found.usual, found.amount, found.difference) == (5000, 13000, 8000)
    assert found.amount == budget_report(database, ["2026-04"]).spent()
    shopping = found.changes[0]
    assert (shopping.usual, shopping.amount) == (0, 8000)
    assert (shopping.count, shopping.average) == (2, 5000)  # the refund only lowers the amount
    assert shopping.largest is not None and shopping.largest.date == date(2026, 4, 11)


def test_unfinished_month_is_compared_up_to_the_same_day(
    database: sqlite3.Connection, save: Save
) -> None:
    for month in ("2026-01", "2026-02", "2026-03"):
        save(*groceries(f"{month}-02", f"{month}-20"))
    save(*groceries("2026-04-02", "2026-04-12"))

    found = compare_with_usual(database, "2026-04")

    assert found is not None
    assert found.until == date(2026, 4, 12)
    assert (found.usual, found.amount) == (5000, 10000)


def test_one_offs_count_only_when_asked_for(database: sqlite3.Connection, save: Save) -> None:
    save(*groceries("2026-01-02", "2026-02-02", "2026-03-02", "2026-04-02"))
    save(("2026-04-28", "-400.00", "Sofa"))
    choose(database, [5], "Shopping", one_off=True)

    hidden = compare_with_usual(database, "2026-04")
    shown = compare_with_usual(database, "2026-04", include_one_offs=True)

    assert hidden is not None and shown is not None
    assert (hidden.difference, shown.difference) == (0, 40000)


@pytest.mark.parametrize("month", ["2025-12", "2026-01", "2026-04", "2026-06", "2026-07"])
def test_nothing_to_say_without_enough_months(
    database: sqlite3.Connection, save: Save, month: str
) -> None:
    # January starts too late to count, so April has only two; June is empty.
    save(*groceries("2026-01-20", "2026-02-02", "2026-03-02", "2026-04-02", "2026-05-30"))
    save(("2026-06-30", "5.00", "Mystery"))

    assert compare_with_usual(database, "2026-05") is not None
    assert compare_with_usual(database, month) is None
