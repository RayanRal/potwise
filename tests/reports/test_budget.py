import sqlite3

from app.classify import Rule, add_rule, choose, set_target
from app.ledger import add_account
from app.reports import BucketTotal, BudgetReport, available_months, budget_report, salary_basis
from tests.conftest import Save


def bucket(report: BudgetReport, name: str) -> BucketTotal:
    return next(item for item in report.buckets if item.name == name)


def test_totals_count_refunds_and_leave_out_transfers_and_unsorted(
    database: sqlite3.Connection, save: Save
) -> None:
    add_rule(database, Rule("Example Employer", "Salary"))
    save(
        ("2026-01-05", "-80.00", "TESCO"),
        ("2026-01-06", "15.00", "TESCO"),
        ("2026-01-07", "-7.00", "Mystery"),
        ("2026-01-08", "-500.00", "Card bill"),
        ("2026-01-31", "2000.00", "Example Employer"),
        ("2026-02-01", "-1.00", "TESCO"),
    )
    save(("2026-01-08", "500.00", "Payment received"), account="Card")

    report = budget_report(database, ["2026-01"])

    assert report.salary == 200000
    assert bucket(report, "Essentials").amount == 6500
    assert report.spent() == 6500
    assert (report.unsorted_count, report.unsorted_amount) == (1, -700)
    assert budget_report(database, ["2026-01", "2026-02"]).spent() == 6600


def test_one_offs_are_a_switch_and_never_count_as_salary(
    database: sqlite3.Connection, save: Save
) -> None:
    save(
        ("2026-01-05", "-80.00", "TESCO"),
        ("2026-01-06", "-900.00", "HMRC"),
        ("2026-01-31", "2000.00", "Pay"),
        ("2026-01-31", "300.00", "Extra pay"),
    )
    choose(database, [3], "Salary", one_off=False)
    choose(database, [4], "Salary", one_off=True)

    hidden = budget_report(database, ["2026-01"])
    shown = budget_report(database, ["2026-01"], include_one_offs=True)

    assert (hidden.hidden_one_offs, shown.hidden_one_offs) == (2, 0)
    assert (hidden.salary, shown.salary) == (200000, 200000)
    assert bucket(hidden, "Income").amount == 200000
    assert bucket(shown, "Income").amount == 200000 + 30000 - 90000


def test_room_left_uses_the_last_salary_before_payday(
    database: sqlite3.Connection, save: Save
) -> None:
    add_rule(database, Rule("Example Employer", "Salary"))
    save(
        ("2026-01-31", "2000.00", "Example Employer"),
        ("2026-02-03", "-450.00", "ASOS"),
        ("2026-03-03", "-650.00", "ASOS"),
    )

    basis = salary_basis(database, "2026-02")

    assert basis is not None
    assert (basis.month, basis.amount) == ("2026-01", 200000)
    february = bucket(budget_report(database, ["2026-02"]), "Leisure")
    march = bucket(budget_report(database, ["2026-03"]), "Leisure")
    assert (basis.room(february), basis.room(march)) == (15000, -5000)
    assert basis.share(february.amount) == 22.5
    set_target(database, "Leisure", None)
    assert basis.room(bucket(budget_report(database, ["2026-02"]), "Leisure")) is None
    assert salary_basis(database, "2025-12") is None


def test_months_include_gaps_across_a_new_year(database: sqlite3.Connection, save: Save) -> None:
    assert available_months(database) == []
    save(("2025-11-05", "-1.00", "TESCO"), ("2026-01-05", "-1.00", "TESCO"))

    assert available_months(database) == ["2025-11", "2025-12", "2026-01"]


def test_other_currencies_are_reported_not_added(database: sqlite3.Connection, save: Save) -> None:
    add_account(database, "Euro", "EUR")
    save(("2026-01-05", "-10.00", "TESCO"))
    save(("2026-01-05", "-99.00", "TESCO"), account="Euro")

    report = budget_report(database, ["2026-01"])

    assert report.spent() == 1000
    assert (report.currency, report.other_currencies) == ("GBP", ("EUR",))
