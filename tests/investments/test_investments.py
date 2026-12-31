import sqlite3
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.database import PotwiseError
from app.investments import (
    Holding,
    add_holding,
    change_holding,
    delete_holding,
    holdings,
    save_snapshot,
    snapshots,
)

DAY = date(2026, 1, 31)
DEPOSIT = Holding(
    "Marcus", "Deposit", "GBP", "Low", "", Decimal("4.90"), date(2026, 1, 1), date(2027, 1, 1)
)
STOCK = Holding("Vanguard", "Shares", "USD", "High", "VOO")


@pytest.fixture
def held(database: sqlite3.Connection) -> None:
    add_holding(database, DEPOSIT)
    add_holding(database, STOCK)


@pytest.mark.usefixtures("held")
def test_a_snapshot_keeps_its_own_exchange_rate(database: sqlite3.Connection) -> None:
    assert [item.holding for item in holdings(database)] == [DEPOSIT, STOCK]
    save_snapshot(database, DAY, {1: 100000, 2: 10001}, {"USD": Decimal("0.75")}, "GBP")
    later = DAY + timedelta(days=28)
    save_snapshot(database, later, {2: 10001}, {"USD": Decimal("0.8")}, "GBP")

    newest, oldest = snapshots(database)

    assert (newest.date, newest.values, newest.total()) == (later, {2: 8001}, 8001)
    assert oldest.values == {1: 100000, 2: 7501}


@pytest.mark.usefixtures("held")
@pytest.mark.parametrize(
    ("day", "amounts", "rate"),
    [
        (date.today() + timedelta(days=1), {1: 1}, "1"),
        (date(26, 1, 31), {1: 1}, "1"),
        (DAY, {}, "1"),
        (DAY, {1: -1}, "1"),
        (DAY, {99: 1}, "1"),
        (DAY, {2: 1}, "0"),
    ],
)
def test_bad_snapshots_are_refused(
    database: sqlite3.Connection, day: date, amounts: dict[int, int], rate: str
) -> None:
    with pytest.raises(PotwiseError):
        save_snapshot(database, day, amounts, {"USD": Decimal(rate)}, "GBP")
    assert snapshots(database) == []


@pytest.mark.usefixtures("held")
def test_an_existing_snapshot_is_never_overwritten_by_accident(
    database: sqlite3.Connection,
) -> None:
    other = date(2026, 2, 28)
    save_snapshot(database, DAY, {1: 100}, {}, "GBP")
    save_snapshot(database, other, {1: 200}, {}, "GBP")

    with pytest.raises(PotwiseError, match="already"):
        save_snapshot(database, DAY, {1: 300}, {}, "GBP", replaces=other)

    assert [item.total() for item in snapshots(database)] == [200, 100]


@pytest.mark.usefixtures("held")
def test_history_is_protected(database: sqlite3.Connection) -> None:
    save_snapshot(database, DAY, {1: 100}, {}, "GBP")

    with pytest.raises(PotwiseError):
        delete_holding(database, 1)
    with pytest.raises(PotwiseError):
        change_holding(database, 1, replace(DEPOSIT, currency="EUR"))
    change_holding(database, 1, replace(DEPOSIT, aer=Decimal("4.1")))
    delete_holding(database, 2)

    assert [item.holding.aer for item in holdings(database)] == [Decimal("4.1")]


@pytest.mark.parametrize(
    "holding",
    [
        replace(DEPOSIT, company=" "),
        replace(DEPOSIT, kind="Lottery"),
        replace(DEPOSIT, risk="Some"),
        replace(DEPOSIT, currency="pounds"),
        replace(DEPOSIT, aer=Decimal(490)),
        replace(DEPOSIT, ends=date(2025, 1, 1)),
        replace(STOCK, aer=Decimal(1)),
    ],
)
def test_bad_holdings_are_refused(database: sqlite3.Connection, holding: Holding) -> None:
    with pytest.raises(PotwiseError):
        add_holding(database, holding)
