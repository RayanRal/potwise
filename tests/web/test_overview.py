import sqlite3
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app.investments import Holding, add_holding, save_snapshot
from app.ledger import set_balance
from tests.conftest import Save

TODAY = date.today()


@pytest.fixture
def holdings(database: sqlite3.Connection) -> None:
    add_holding(database, Holding("Broker", "Shares", "GBP", risk="High"))
    add_holding(database, Holding("Old job", "Pension", "GBP", counts=False))
    add_holding(database, Holding("My bank", "Current", "GBP", account_id=1))
    save_snapshot(database, TODAY, {1: 100000, 2: 500000, 3: 70000}, {}, "GBP")


@pytest.mark.usefixtures("holdings")
def test_total_has_accounts_and_holdings_once(browser: TestClient, save: Save) -> None:
    save(("2026-01-05", "-10.00", "Cafe"))
    page = browser.get("/").text
    assert "Not in it yet: Bank, Card" in page and "Add its balance" in page

    browser.post("/account", data={"id": "1", "amount": "750.25", "day": str(TODAY)})
    page = browser.post("/account", data={"id": "2", "amount": "-250", "day": str(TODAY)}).text

    assert "You have £1,500." in page  # 750.25 less 250 owed, and 1,000 of shares
    assert "£6,500 with everything included" in page
    assert "−£250.00" in page and f"{TODAY.day} {TODAY:%b}" in page
    assert "once there are two dates to compare" in page
    assert "Not in it yet" not in page
    assert "Shares, high risk" in page and "£1,000</strong> 67%" in page
    assert "Pension <strong>" not in page  # the split is only of what is in the total
    assert "My bank" not in page  # the statements already have it


def test_total_over_time_uses_what_was_in_the_accounts_then(
    browser: TestClient, database: sqlite3.Connection, save: Save
) -> None:
    today, month_ago, year_ago, long_ago = (
        TODAY - timedelta(days=days) for days in (0, 40, 400, 800)
    )
    add_holding(database, Holding("Broker", "Shares", "GBP"))
    for day, amount in ((long_ago, 9000), (year_ago, 5000), (month_ago, 100000), (today, 120000)):
        save_snapshot(database, day, {1: amount}, {}, "GBP")
    save((str(TODAY - timedelta(days=410)), "-1.00", "Cafe"), (str(today), "-50.00", "Cafe"))
    set_balance(database, 1, today, 20000)

    page = browser.get("/").text

    assert "You have £1,400, up £150 since" in page  # £1,000 and £250 before the last cafe
    assert "That is £1,100 more than on" in page
    line = page.split("Spending by month")[0]
    assert line.count('class="column"') == 3  # the oldest snapshot is from before the statements


def test_overview_sums_up_the_latest_month(browser: TestClient, save: Save) -> None:
    save(*((f"2026-0{month}-01", "-50.00", "TESCO") for month in range(1, 5)))
    save(("2026-04-28", "-90.00", "ASOS"))

    page = browser.get("/").text

    assert "There are no balances yet." in page
    assert "April 2026" in page and "You spent £90 more than usual, mostly on Shopping." in page
    assert page.count('class="column"') == 4  # spending by month


def test_unknown_account_is_not_found(browser: TestClient) -> None:
    assert browser.get("/account?id=99").status_code == 404
