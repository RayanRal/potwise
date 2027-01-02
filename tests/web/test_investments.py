import sqlite3
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app.classify import Rule, add_rule
from app.web.common import short_day
from tests.conftest import Save

TODAY = date.today()
EARLIER = TODAY - timedelta(days=30)


@pytest.fixture
def held(browser: TestClient) -> None:
    """Holding 1 is a deposit and 2 a dollar stock."""
    deposit = {"company": "Marcus", "kind": "Deposit", "risk": "Low", "currency": "GBP"}
    stock = {"company": "Vanguard", "kind": "Shares", "risk": "High", "currency": "usd"}
    browser.post("/investments/holding", data=deposit | {"aer": "4.9%", "ends": "2020-01-31"})
    browser.post("/investments/holding", data=stock | {"name": "VOO"})


@pytest.mark.usefixtures("held")
def test_snapshots_show_progress_in_one_currency(browser: TestClient) -> None:
    first = {"day": str(EARLIER), "amount_1": "1,000", "amount_2": "200", "rate_USD": "0.75"}
    browser.post("/investments/snapshot", data=first)
    form = browser.get("/investments/snapshot").text
    assert 'value="1000.00"' in form and 'value="0.75"' in form  # starts from the last one

    page = browser.post(
        "/investments/snapshot", data=first | {"day": str(TODAY), "amount_2": "240"}
    )

    assert "4.9% AER" in page.text and "ended" in page.text
    assert "Vanguard · VOO" in page.text and "$240 at 0.75" in page.text
    assert "£1,180" in page.text and "£1,150" in page.text
    assert "+£30" in page.text and "+2.6%" in page.text
    assert page.text.count('class="column"') == 2


@pytest.mark.usefixtures("held")
def test_pensions_are_left_out_until_everything_is_included(browser: TestClient) -> None:
    pension = {"company": "Workplace", "kind": "Pension", "currency": "GBP"}
    browser.post("/investments/holding", data=pension)
    amounts = {"day": str(TODAY), "amount_1": "1000", "amount_3": "500"}

    page = browser.post("/investments/snapshot", data=amounts).text

    assert '<p class="figure">£1,000</p>' in page and "£1,500" not in page
    assert "not in total" in page and "1 left out" in page
    assert '<p class="figure">£1,500</p>' in browser.get("/investments?everything=True").text
    browser.post("/investments/holding", data=pension | {"id": "3", "counts": "true"})
    assert '<p class="figure">£1,500</p>' in browser.get("/investments").text


@pytest.mark.usefixtures("held")
def test_total_over_time_and_the_yearly_share(browser: TestClient) -> None:
    browser.post("/investments/snapshot", data={"day": "2023-04-01", "amount_1": "1000"})
    browser.post("/investments/snapshot", data={"day": "2024-05-01", "amount_1": "1500"})
    browser.post("/investments/yearly", data={"percent": "4", "source": "typed", "minimum": "120"})

    page = browser.get("/investments").text

    assert "+£500" in page and page.count('class="column"') == 2 and "Jan 2024" in page
    assert "£60" in page and "50% of the £120 a year you need" in page
    assert (
        browser.post("/investments/yearly", data={"percent": "0", "source": "typed"}).status_code
        == 400
    )


@pytest.mark.usefixtures("held")
def test_a_snapshot_can_be_corrected_moved_and_deleted(browser: TestClient) -> None:
    browser.post("/investments/snapshot", data={"day": str(TODAY), "amount_1": "1000"})
    assert 'value="1000.00"' in browser.get(f"/investments/snapshot?day={TODAY}").text

    moved = {"day": str(EARLIER), "replaces": str(TODAY), "amount_1": "900"}
    page = browser.post("/investments/snapshot", data=moved).text

    assert "£900" in page and "£1,000</td>" not in page and f"day={TODAY}" not in page
    page = browser.post("/investments/snapshot/delete", data={"day": str(EARLIER)}).text
    assert "No amounts yet" in page


@pytest.mark.usefixtures("held")
@pytest.mark.parametrize(
    "form",
    [
        {"day": "soon", "amount_1": "1"},
        {"day": str(TODAY), "amount_1": "lots"},
        {"day": str(TODAY), "amount_2": "1", "rate_USD": "NaN"},
    ],
)
def test_unreadable_entries_are_refused(browser: TestClient, form: dict[str, str]) -> None:
    assert browser.post("/investments/snapshot", data=form).status_code == 400


def test_a_change_is_split_into_added_money_and_growth(
    browser: TestClient, database: sqlite3.Connection, save: Save
) -> None:
    add_rule(database, Rule("Vanguard", "Investing"))
    save(("2026-01-01", "-1.00", "TESCO"), ("2026-02-10", "-500.00", "Vanguard"))
    save(("2026-03-31", "-1.00", "TESCO"))
    for kind, company in (("Current", "HSBC"), ("Shares", "Vanguard"), ("Shares", "Work")):
        holding = {"company": company, "kind": kind, "currency": "GBP"}
        browser.post("/investments/holding", data=holding)
    first = {"day": "2026-01-31", "amount_1": "1000", "amount_2": "10000", "amount_3": "100"}
    second = {"day": "2026-02-28", "amount_1": "1200", "amount_2": "10800", "amount_3": "150"}
    browser.post("/investments/snapshot", data=first)

    page = browser.post("/investments/snapshot", data=second | {"added_3": "50"}).text

    # £1,050 more: £200 kept, £500 moved, £50 from elsewhere, and so £300 of growth.
    assert "You added: <strong>+£750</strong>" in page
    assert "Growth: <strong>+£300</strong>" in page and "may be off" not in page
    assert 'value="50.00"' in browser.get("/investments/snapshot?day=2026-02-28").text
    without = second | {"replaces": "2026-02-28", "amount_3": ""}
    browser.post("/investments/snapshot", data=without)
    browser.post("/investments/snapshot", data=second | {"day": "2026-04-30"})
    page = browser.get("/investments").text
    assert (
        "New: Work" in page
        and f"Statements end on {short_day('2026-03-31')}," in page
        and "may be off" in page
    )
    refused = second | {"day": "2026-03-01", "added_1": "50"}
    assert browser.post("/investments/snapshot", data=refused).status_code == 400


@pytest.mark.usefixtures("held")
def test_yearly_needs_come_from_real_spending(browser: TestClient, save: Save) -> None:
    save(
        ("2026-01-01", "-100.00", "TESCO"),
        ("2026-02-10", "-200.00", "TESCO"),
        ("2026-02-11", "-30.00", "ASOS"),
        ("2026-03-10", "-999.00", "TESCO"),  # March is not over
    )
    browser.post("/investments/snapshot", data={"day": "2026-01-01", "amount_1": "45000"})

    assert "100% of the £1,800 a year you spend on essentials" in browser.get("/investments").text
    page = browser.get("/investments/yearly").text
    assert "January 2026 to February 2026" in page and "only 2 full months" in page

    both = {"percent": "4", "source": "spending", "buckets": ["Essentials", "Leisure"]}
    assert "£1,980 a year" in browser.post("/investments/yearly", data=both).text
    nothing = {"percent": "4", "source": "spending"}
    assert browser.post("/investments/yearly", data=nothing).status_code == 400


def test_risk_is_compared_with_a_target(browser: TestClient) -> None:
    for company, risk in (("Marcus", "Low"), ("Vanguard", "High")):
        holding = {"company": company, "kind": "Shares", "risk": risk, "currency": "GBP"}
        browser.post("/investments/holding", data=holding)
    amounts = {"day": "2026-01-31", "amount_1": "600", "amount_2": "400"}
    assert "Set a target" in browser.post("/investments/snapshot", data=amounts).text

    page = browser.post("/investments/risk", data={"low": "40", "high": "60"}).text

    assert "<strong>£200</strong> from low to high risk would reach your target" in page
    assert browser.post("/investments/risk", data={"high": "60"}).status_code == 400
    assert browser.post("/investments/risk", data={"high": "99.5"}).status_code == 400
