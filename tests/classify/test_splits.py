import sqlite3
from datetime import date

import pytest

from app.classify import Rule, add_rule, join_back, parts, split_off
from app.database import PotwiseError
from app.reports import budget_report, money_saved, salary_basis
from app.taxes import set_period
from tests.conftest import Save


@pytest.fixture
def pay(database: sqlite3.Connection, save: Save) -> None:
    """Transaction 1 is a salary with a bonus in it."""
    add_rule(database, Rule("Example Employer", "Salary"))
    save(("2026-03-31", "5000.00", "Example Employer"))


def by_category(database: sqlite3.Connection) -> dict[str, int]:
    report = budget_report(database, ["2026-03"])
    return {line.name: line.amount for bucket in report.buckets for line in bucket.categories}


@pytest.mark.usefixtures("pay")
def test_bonus_does_not_raise_the_limits(database: sqlite3.Connection) -> None:
    split_off(database, 1, "Bonus", 300000)

    basis = salary_basis(database, "2026-03")
    assert basis is not None and basis.amount == 200000
    assert budget_report(database, ["2026-03"]).salary == 200000
    assert by_category(database) == {"Salary": 200000, "Bonus": 300000}

    split_off(database, 1, "Bonus", 100000)  # corrects the amount
    assert by_category(database) == {"Salary": 400000, "Bonus": 100000}

    join_back(database, 1, "Bonus")
    assert by_category(database) == {"Salary": 500000}


def test_parts_of_a_payment_keep_its_sign_and_the_rest_waits_to_be_sorted(
    database: sqlite3.Connection, save: Save
) -> None:
    save(("2026-03-05", "-50.00", "Mystery shop"))
    split_off(database, 1, "Groceries", 2000)

    report = budget_report(database, ["2026-03"])

    assert by_category(database) == {"Groceries": 2000}
    assert (report.unsorted_count, report.unsorted_amount) == (1, -3000)
    assert parts(database)[1][0].amount == -2000


def test_rest_can_still_cover_a_period(database: sqlite3.Connection, save: Save) -> None:
    save(("2026-03-31", "-900.00", "HMRC"))
    split_off(database, 1, "Bank fees", 30000)
    set_period(database, 1, "2026-02", "2026-03")

    assert by_category(database) == {"Income tax": -30000}  # half of the other 600
    # The rule marks the payment as a one-off, and so its part.
    assert budget_report(database, ["2026-03"], include_one_offs=True).spent() == 30000


def test_only_the_saved_part_counts_as_moved(database: sqlite3.Connection, save: Save) -> None:
    save(("2026-03-05", "-50.00", "Example Broker"))
    split_off(database, 1, "Investing", 4000)

    saved = money_saved(database, date(2026, 3, 1), date(2026, 3, 31))

    assert (saved.amount, saved.unsorted_count) == (4000, 1)


@pytest.mark.usefixtures("pay")
@pytest.mark.parametrize(("category", "amount"), [("Bonus", 0), ("Bonus", 500000), ("Salary", 100)])
def test_refuses_impossible_parts(database: sqlite3.Connection, category: str, amount: int) -> None:
    with pytest.raises(PotwiseError):
        split_off(database, 1, category, amount)
    assert parts(database) == {}
