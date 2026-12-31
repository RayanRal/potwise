import sqlite3
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.investments import Holding, add_holding, save_snapshot
from tests.conftest import Save

TODAY = date.today()


@pytest.fixture
def holdings(database: sqlite3.Connection) -> None:
    add_holding(database, Holding("Broker", "Shares", "GBP"))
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

    assert '<p class="figure">£1,500</p>' in page  # 750.25 less 250 owed, and 1,000 of shares
    assert "£6,500 with everything included" in page
    assert "−£250.00" in page and str(TODAY) in page
    assert "Not in it yet" not in page
    assert "My bank" not in page  # the statements already have it


def test_unknown_account_is_not_found(browser: TestClient) -> None:
    assert browser.get("/account?id=99").status_code == 404
