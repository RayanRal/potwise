import sqlite3
from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.database import PotwiseError
from app.importers import Statement, Transaction
from app.ledger import account_balances, balances_on, import_statements, set_balance
from tests.conftest import Save


def bank(database: sqlite3.Connection) -> tuple[int | None, str]:
    account = account_balances(database)[0]
    return account.amount, str(account.updated)


def test_later_transactions_are_added_to_a_known_balance(
    database: sqlite3.Connection, save: Save
) -> None:
    save(("2026-01-05", "-10.00", "Cafe"))
    assert bank(database) == (None, "2026-01-05")

    set_balance(database, 1, date(2026, 1, 5), 10000)
    save(("2026-01-07", "-1.50", "Cafe"))
    save(("2026-01-02", "-5.00", "Older"))

    assert bank(database) == (9850, "2026-01-07")
    with pytest.raises(PotwiseError, match="future"):
        set_balance(database, 1, date.today() + timedelta(days=1), 0)


def test_past_balances_undo_or_add_what_happened_in_between(
    database: sqlite3.Connection, save: Save
) -> None:
    save(
        ("2026-01-05", "-10.00", "Cafe"),
        ("2026-01-08", "-20.00", "Cafe"),
        ("2026-01-12", "-40.00", "Cafe"),
    )
    assert balances_on(database, date(2026, 1, 8)) == {}
    set_balance(database, 1, date(2026, 1, 8), 10000)

    found = [balances_on(database, date(2026, 1, day)).get(1) for day in (4, 5, 7, 8, 11, 12)]

    assert found == [None, 12000, 12000, 10000, 10000, 6000]


def test_statement_balance_counts_only_when_it_is_newer(database: sqlite3.Connection) -> None:
    def read(day: date, balance: str) -> None:
        cafe = Transaction(date(2026, 1, 1), Decimal(-1), "Cafe")
        statement = Statement("OFX", (cafe,), closing_balance=Decimal(balance), closing_date=day)
        import_statements(database, [statement], "file", "Bank")

    read(date(2026, 1, 9), "70.00")
    read(date(2026, 1, 3), "50.00")
    assert bank(database) == (7000, "2026-01-09")

    read(date(2026, 1, 12), "60.00")  # nothing new in it except the balance
    assert bank(database) == (6000, "2026-01-12")
