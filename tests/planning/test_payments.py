import sqlite3
from datetime import date

import pytest

from app.classify import Rule, add_rule
from app.database import _MIGRATIONS, PotwiseError, default_path, open_database
from app.planning import PlannedPayment, add_payment, payments
from app.reports import available_months, budget_report, salary_basis
from tests.conftest import Save


def test_only_its_own_month_and_bucket_have_less_room(
    database: sqlite3.Connection, save: Save
) -> None:
    add_rule(database, Rule("Example Employer", "Salary"))
    save(("2026-01-05", "-80.00", "TESCO"), ("2026-01-31", "2000.00", "Example Employer"))
    add_payment(database, PlannedPayment(date(2026, 2, 10), "Rent", "Rent", 30000))
    basis = salary_basis(database, "2026-02")
    assert basis is not None

    def room(month: str) -> dict[str, int | None]:
        return {item.name: basis.room(item) for item in budget_report(database, [month]).buckets}

    assert room("2026-01")["Essentials"] == 100000 - 8000
    assert room("2026-02")["Essentials"] == 100000 - 30000
    assert room("2026-02")["Leisure"] == room("2026-01")["Leisure"]
    assert budget_report(database, ["2026-02"]).spent() == 0
    assert available_months(database) == ["2026-01"]
    assert available_months(database, include_planned=True) == ["2026-01", "2026-02"]


@pytest.mark.parametrize(
    "payment",
    [
        PlannedPayment(date(2026, 2, 10), " ", "Rent", 100),
        PlannedPayment(date(2026, 2, 10), "Rent", "Rent", 0),
        PlannedPayment(date(26, 2, 10), "Rent", "Rent", 100),
        PlannedPayment(date(2026, 2, 10), "Rent", "Nonsense", 100),
        PlannedPayment(date(2026, 2, 10), "Pay", "Salary", 100),
    ],
)
def test_mistakes_are_refused(database: sqlite3.Connection, payment: PlannedPayment) -> None:
    with pytest.raises(PotwiseError):
        add_payment(database, payment)
    assert payments(database) == []


def test_an_older_database_is_upgraded_with_its_data(
    monkeypatch: pytest.MonkeyPatch, tmp_path: object
) -> None:
    monkeypatch.setenv("POTWISE_DB", f"{tmp_path}/old.db")
    with monkeypatch.context() as patch:
        patch.setattr("app.database._MIGRATIONS", _MIGRATIONS[:2])
        old = open_database()
        old.execute("INSERT INTO accounts (name, currency) VALUES ('Bank', 'GBP')")
        old.close()

    upgraded = open_database(default_path())

    assert upgraded.execute("SELECT name FROM accounts").fetchone()[0] == "Bank"
    assert payments(upgraded) == []
    upgraded.close()
