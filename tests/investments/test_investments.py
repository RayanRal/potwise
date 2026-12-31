import sqlite3
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from app.database import _MIGRATIONS, PotwiseError, open_database
from app.investments import (
    Holding,
    Point,
    add_earlier_totals,
    add_holding,
    change_holding,
    delete_holding,
    earlier_totals,
    explain_change,
    holdings,
    progress,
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

    assert (newest.date, newest.values) == (later, {2: 8001})
    assert oldest.values == {1: 100000, 2: 7501}
    assert (oldest.total({1, 2}), oldest.total({1})) == (107501, 100000)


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

    assert [item.total({1}) for item in snapshots(database)] == [200, 100]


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


def test_only_debts_and_overdrafts_can_be_negative(database: sqlite3.Connection) -> None:
    add_holding(database, Holding("Amex", "Credit", "GBP"))
    add_holding(database, Holding("HSBC", "Current", "GBP"))
    add_holding(database, STOCK)
    save_snapshot(database, DAY, {1: -250000, 2: -100}, {}, "GBP")
    assert snapshots(database)[0].total({1, 2}) == -250100

    for amounts in ({1: 250000}, {3: -1}):
        with pytest.raises(PotwiseError):
            save_snapshot(database, date(2026, 2, 1), amounts, {"USD": Decimal(1)}, "GBP")


def test_progress_joins_earlier_totals_with_snapshots(database: sqlite3.Connection) -> None:
    add_holding(database, DEPOSIT)
    add_holding(database, Holding("Work", "Pension", "GBP", counts=False))
    save_snapshot(database, DAY, {1: 100, 2: 50}, {}, "GBP")
    text = "Date\tTotal\n01/12/2025\t£1,234\n31/01/2026\t£9\n"
    assert add_earlier_totals(database, text) == 2
    add_earlier_totals(database, "2025-12-01 1,235.50")  # corrects the first

    held, saved, earlier = holdings(database), snapshots(database), earlier_totals(database)

    december = Point(date(2025, 12, 1), 123550)
    assert progress(held, saved, earlier) == [december, Point(DAY, 100)]
    assert progress(held, saved, earlier, include_all=True) == [Point(DAY, 150)]


@pytest.mark.parametrize(
    "bad", ["", "soon £5", "13/13/2025 £5", "01/12/2025", "01/12/2099 £5", "01/11/2025 £6"]
)
def test_earlier_totals_are_added_all_or_none(database: sqlite3.Connection, bad: str) -> None:
    text = f"01/11/2025\t£5\n{bad}" if bad else ""
    with pytest.raises(PotwiseError):
        add_earlier_totals(database, text)
    assert earlier_totals(database) == []


def test_snapshots_saved_by_the_first_version_survive_the_upgrade(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "old.db"
    with monkeypatch.context() as patch:
        patch.setattr("app.database._MIGRATIONS", _MIGRATIONS[:5])
        old = open_database(path)
        old.executescript(
            "INSERT INTO holdings (company, kind, currency, name) "
            "VALUES ('A', 'Shares', 'GBP', '');"
            "INSERT INTO snapshots VALUES (1, '2026-01-31');"
            "INSERT INTO snapshot_amounts VALUES (1, 1, 500);"
        )
        old.close()

    upgraded = open_database(path)

    assert [item.holding for item in holdings(upgraded)] == [Holding("A", "Shares", "GBP")]
    assert snapshots(upgraded)[0].amounts == {1: 500}
    upgraded.close()


def test_exchange_rates_are_growth_and_uncounted_holdings_are_ignored(
    database: sqlite3.Connection,
) -> None:
    add_holding(database, Holding("Mono", "Current", "USD"))
    add_holding(database, STOCK)
    add_holding(database, Holding("Work", "Pension", "GBP", counts=False))
    save_snapshot(database, DAY, {1: 1000, 2: 1000, 3: 700}, {"USD": Decimal("0.5")}, "GBP")
    amounts, rate = {1: 1200, 2: 1000, 3: 900}, {"USD": Decimal("0.6")}
    save_snapshot(database, date(2026, 2, 28), amounts, rate, "GBP")
    after, before = snapshots(database)

    change = explain_change(before, after, holdings(database), {1, 2}, moved=0)

    assert (change.total, change.added(), change.growth()) == (320, 120, 200)


def test_a_new_investment_is_pointed_out_and_a_sold_one_is_no_loss(
    database: sqlite3.Connection,
) -> None:
    add_holding(database, DEPOSIT)
    add_holding(database, replace(DEPOSIT, company="Other bank"))
    save_snapshot(database, DAY, {1: 1000}, {}, "GBP")
    save_snapshot(database, date(2026, 2, 28), {2: 400}, {}, "GBP")
    after, before = snapshots(database)

    # £10 came back to the bank and £4 went out to the new one.
    change = explain_change(before, after, holdings(database), {1, 2}, moved=-600)

    assert (change.total, change.growth(), change.new) == (-600, 0, ("Other bank",))
