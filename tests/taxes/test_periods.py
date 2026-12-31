import sqlite3

import pytest

from app.classify import Rule, add_rule, choose
from app.database import PotwiseError
from app.reports import BudgetReport, budget_report, salary_basis
from app.taxes import set_period
from tests.conftest import Save


@pytest.fixture
def tax(database: sqlite3.Connection, save: Save) -> None:
    """Transaction 1 is a £1,000 tax payment and 2 is salary."""
    add_rule(database, Rule("Example Employer", "Salary"))
    save(("2026-01-31", "-1000.00", "HMRC"), ("2026-01-31", "2000.00", "Example Employer"))


def income(report: BudgetReport) -> int:
    return next(item.amount for item in report.buckets if item.name == "Income")


@pytest.mark.usefixtures("tax")
def test_equal_parts_add_up_to_the_exact_amount(database: sqlite3.Connection) -> None:
    set_period(database, 1, "2025-12", "2026-02")
    months = ["2025-12", "2026-01", "2026-02"]

    parts = [income(budget_report(database, [month])) for month in months]

    assert parts == [-33334, 200000 - 33333, -33333]
    assert income(budget_report(database, months)) == 200000 - 100000
    assert income(budget_report(database, ["2025-11", "2026-03"])) == 0


@pytest.mark.usefixtures("tax")
def test_limits_still_use_salary_only_and_one_offs_make_no_difference(
    database: sqlite3.Connection,
) -> None:
    before = salary_basis(database, "2026-01")
    set_period(database, 1, "2026-01", "2026-04")

    hidden = budget_report(database, ["2026-01"])
    shown = budget_report(database, ["2026-01"], include_one_offs=True)

    assert salary_basis(database, "2026-01") == before
    assert hidden.salary == 200000
    assert income(hidden) == income(shown) == 200000 - 25000
    assert hidden.hidden_one_offs == 0


@pytest.mark.usefixtures("tax")
def test_moving_it_out_of_income_counts_it_when_paid(database: sqlite3.Connection) -> None:
    set_period(database, 1, "2026-01", "2026-04")

    choose(database, [1], "Bank fees", one_off=False)

    report = budget_report(database, ["2026-01"])
    assert (income(report), report.spent(), report.spread) == (200000, 100000, ())


@pytest.mark.usefixtures("tax")
@pytest.mark.parametrize(
    ("transaction_id", "first", "last"),
    [
        (2, "2026-01", "2026-04"),  # salary
        (99, "2026-01", "2026-04"),
        (1, "2026-04", "2026-01"),
        (1, "2026-13", "2027-01"),
        (1, "2006-01", "2026-01"),
    ],
)
def test_mistakes_are_refused(
    database: sqlite3.Connection, transaction_id: int, first: str, last: str
) -> None:
    with pytest.raises(PotwiseError):
        set_period(database, transaction_id, first, last)
    assert database.execute("SELECT count(*) FROM covered_periods").fetchone()[0] == 0
