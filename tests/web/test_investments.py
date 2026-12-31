from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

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


def test_earlier_totals_and_the_yearly_share_work_without_holdings(browser: TestClient) -> None:
    browser.post("/investments/earlier", data={"text": "01/04/2023\t£1,000\n01/05/2024\t£1,500"})
    browser.post("/investments/yearly", data={"percent": "4", "minimum": "120"})

    page = browser.get("/investments").text

    assert "+£500" in page and page.count('class="column"') == 2 and "Jan 2024" in page
    assert "£60" in page and "50% of your yearly minimum of £120" in page
    browser.post("/investments/earlier/delete", data={"day": "2023-04-01"})
    assert "£1,000</td>" not in browser.get("/investments/earlier").text
    assert browser.post("/investments/yearly", data={"percent": "0"}).status_code == 400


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
