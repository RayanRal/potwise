import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.classify import Rule, add_rule
from tests.conftest import Save


@pytest.fixture
def january(database: sqlite3.Connection, save: Save) -> None:
    add_rule(database, Rule("Example Employer", "Salary"))
    save(
        ("2026-01-05", "-80.00", "TESCO"),
        ("2026-01-06", "-600.00", "ASOS"),
        ("2026-01-07", "-7.00", "Mystery <b>Shop</b>"),
        ("2026-01-08", "-900.00", "HMRC"),
        ("2026-01-31", "2000.00", "Example Employer"),
    )


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/month",
        "/year",
        "/transactions",
        "/review",
        "/investments",
        "/import",
        "/settings",
    ],
)
def test_every_page_opens_without_any_data(browser: TestClient, path: str) -> None:
    assert browser.get(path).status_code == 200


@pytest.mark.usefixtures("january")
def test_month_page_shows_room_left_and_the_one_off_switch(browser: TestClient) -> None:
    page = browser.get("/month").text

    assert "January 2026" in page
    assert "£80 spent" in page
    assert "£920 <small>left" in page  # 50% of £2,000, less £80
    assert "1 not sorted yet" in page
    assert "1 hidden" in page and "Income tax" not in page
    assert "Income tax" in browser.get("/month?month=2026-01&one_offs=True").text


def test_month_page_compares_with_a_usual_month_after_the_pots(
    browser: TestClient, save: Save
) -> None:
    save(
        *((f"2026-0{month}-01", "-50.00", "TESCO") for month in range(1, 4)),
        ("2026-04-10", "-50.00", "TESCO"),
        ("2026-04-28", "-90.00", "ASOS <b>"),
    )

    page = browser.get("/month").text

    assert "You spent £90 more than usual, mostly on Shopping." in page
    assert "£50 →</span> <strong>£140<" in page and "£0 →</span> <strong>£90<" in page
    assert "£90 to Asos &lt;b&gt; on 28 April." in page
    assert "than usual" not in browser.get("/month?month=2026-03").text  # too little to go by


@pytest.mark.usefixtures("january")
def test_month_page_says_when_savings_were_used(
    browser: TestClient, database: sqlite3.Connection, save: Save
) -> None:
    add_rule(database, Rule("Savings", "Savings"))
    save(("2026-01-20", "700.00", "From Savings"))

    page = browser.get("/month").text

    assert "taken out" in page and "still to go" not in page


@pytest.mark.usefixtures("january")
def test_upcoming_payment_is_taken_off_until_removed(browser: TestClient) -> None:
    payment = {"name": "Boiler", "amount": "£1,120.50", "day": "2026-01-30", "category": "Rent"}

    done = {"payment_id": "1", "month": "2026-01"}

    assert "£1,120.50" in browser.post("/upcoming", data=payment).text
    page = browser.get("/month").text
    assert "Boiler" in page and "£200 <small>over" in page  # £920 less £1,120.50

    assert "Boiler" not in browser.post("/upcoming/remove", data=done).text
    assert "£920" in browser.get("/month").text


@pytest.mark.usefixtures("january")
def test_later_months_open_when_something_is_planned(browser: TestClient) -> None:
    payment = {"name": "Trip", "amount": "100", "day": "2026-03-10", "category": "Travel"}
    assert "March 2026" in browser.post("/upcoming", data=payment).text

    assert "January 2026" in browser.get("/month").text  # still opens on the latest statements
    march = browser.get("/month?month=2026-03").text
    assert "Trip" in march and "January's salary" in march
    assert browser.get("/month?month=2026-04").status_code == 404
    assert "month=2026-03#upcoming" in browser.get("/month").text
    done = browser.post("/upcoming/remove", data={"payment_id": "1", "month": "2026-03"})
    assert done.status_code == 200 and "January 2026" in done.text  # March is gone


@pytest.mark.usefixtures("january")
def test_menu_counts_what_is_left_to_sort(browser: TestClient) -> None:
    assert 'title="1 to sort"' in browser.get("/year").text
    choice = {"transaction_ids": "3", "category": "Shopping", "apply_to": "these"}

    assert "to sort" not in browser.post("/choose", data=choice).text


@pytest.mark.parametrize("amount", ["lots", "0", "-5", "1.234"])
def test_upcoming_payment_needs_a_real_amount(browser: TestClient, amount: str) -> None:
    payment = {"name": "Trip", "amount": amount, "day": "2026-03-10", "category": "Travel"}

    assert browser.post("/upcoming", data=payment).status_code == 400


@pytest.mark.usefixtures("january")
def test_tax_is_spread_from_its_own_page_and_can_be_put_back(browser: TestClient) -> None:
    assert "Months it covers" in browser.get("/transactions/4").text
    assert "Months it covers" not in browser.get("/transactions/1").text  # groceries
    assert "Months it covers" not in browser.get("/transactions/5").text  # salary
    period = {"transaction_id": "4", "first_month": "2025-11", "last_month": "2026-01"}

    browser.post("/period", data=period)

    page = browser.get("/month").text
    assert "−£300" in page and "spread over 3 months" in page
    assert "£1,700" in page and "1 hidden" not in page  # £2,000 less a third of £900
    assert "covers Nov 2025 to Jan 2026" in browser.get("/transactions?year=2026").text
    assert "HMRC" in browser.get("/transactions?month=2025-12&category=Income+tax").text
    assert "HMRC" not in browser.get("/transactions?month=2025-12").text

    browser.post("/period", data={"transaction_id": "4"})
    assert "1 hidden" in browser.get("/month").text
    assert browser.post("/period", data=period | {"last_month": "soon"}).status_code == 400


@pytest.mark.usefixtures("january")
def test_year_page_draws_the_chart(browser: TestClient) -> None:
    page = browser.get("/year").text

    assert page.count('class="column"') == 1
    assert "Leisure: £600" in page


def test_year_page_shades_months_well_above_the_middle_one(browser: TestClient, save: Save) -> None:
    save(*((f"2026-0{month}-01", "-500.00", "TESCO") for month in range(1, 4)))
    assert 'class="number high"' not in browser.get("/year").text

    save(("2026-04-01", "-900.00", "TESCO"))

    assert browser.get("/year").text.count('class="number high"') == 2  # the bucket and category


@pytest.mark.usefixtures("january")
def test_sorting_from_the_review_page(browser: TestClient) -> None:
    page = browser.get("/review").text
    assert "Mystery &lt;b&gt;Shop" in page and "<b>Shop" not in page

    choice = {"transaction_ids": "3", "category": "Gifts", "apply_to": "these"}
    response = browser.post("/choose", data=choice, follow_redirects=False)

    assert (response.status_code, response.headers["location"]) == (303, "/review")
    assert "Everything is sorted" in browser.get("/review").text
    assert "Your choice" in browser.get("/transactions/3").text


@pytest.mark.usefixtures("january")
def test_problems_are_explained(browser: TestClient) -> None:
    choice = {
        "transaction_ids": "3",
        "category": "Gifts",
        "apply_to": "similar",
        "pattern": "Other",
    }

    response = browser.post("/choose", data=choice)

    assert response.status_code == 400
    assert "does not match" in response.text


@pytest.mark.usefixtures("january")
def test_transactions_are_listed_for_one_month_or_year(browser: TestClient, save: Save) -> None:
    save(("2025-12-05", "-5.00", "Bakery"))

    december = browser.get("/transactions?month=2025-12").text
    assert "1 found" in december and "Bakery" in december
    year = browser.get("/transactions?year=2026").text
    assert "5 found" in year and "Bakery" not in year
    assert "/transactions?month=2026-01" in browser.get("/month").text
    assert "/transactions?year=2026" in browser.get("/year").text
    assert browser.get("/transactions", follow_redirects=False).headers["location"] == "/month"
    assert browser.get("/transactions?month=soon").status_code == 404


@pytest.mark.usefixtures("january")
def test_filters_and_settings(browser: TestClient) -> None:
    page = browser.get("/transactions?month=2026-01&category=Groceries").text
    assert 'title="TESCO"' in page and "HMRC" not in page

    browser.post("/settings/targets", data={"Leisure": "35", "Essentials": ""})
    browser.post("/settings/categories", data={"name": "Pets", "bucket": "Essentials"})

    settings = browser.get("/settings").text
    assert 'value="35"' in settings and "Pets" in settings
    assert browser.post("/settings/targets", data={"Leisure": "lots"}).status_code == 400


def test_other_sites_cannot_use_the_app(browser: TestClient) -> None:
    category = {"name": "Pets", "bucket": "Essentials"}
    elsewhere = {"origin": "https://example.com"}

    assert browser.post("/settings/categories", data=category, headers=elsewhere).status_code == 403
    assert browser.get("/", headers={"host": "example.com"}).status_code == 400
    same = {"origin": "http://127.0.0.1:8000"}
    assert browser.post("/settings/categories", data=category, headers=same).status_code == 200


def test_never_redirects_to_another_site(browser: TestClient, save: Save) -> None:
    save(("2026-01-07", "-7.00", "Mystery"))
    choice = {"transaction_ids": "1", "category": "Gifts", "apply_to": "these"}

    for back in ("https://example.com", "//example.com"):
        response = browser.post("/choose", data=choice | {"back": back}, follow_redirects=False)
        assert response.headers["location"] == "/"


def test_bonus_can_be_split_off_a_salary(
    browser: TestClient, database: sqlite3.Connection, save: Save
) -> None:
    add_rule(database, Rule("Example Employer", "Salary"))
    save(
        ("2026-02-27", "2000.00", "Example Employer"),
        ("2026-03-31", "5000.00", "Example Employer"),
    )
    assert 'value="3000.00"' in browser.get("/transactions/2").text  # above February's

    part = {"transaction_id": "2", "category": "Bonus", "amount": "3,000"}
    assert "£3,000.00 is Bonus" in browser.post("/split", data=part).text
    assert "March's salary of £2,000" in browser.get("/month?month=2026-03").text
    listed = browser.get("/transactions?month=2026-03&category=Bonus").text
    assert "1 found" in listed and "£3,000.00 is Bonus" in listed

    assert "£3,000.00 is Bonus" not in browser.post("/split/undo", data=part).text


def test_monthly_payments_are_found_added_and_ticked_off(browser: TestClient, save: Save) -> None:
    save(*((f"2026-0{month}-01", "-59.00", "THAMES WATER") for month in range(1, 4)))
    page = browser.get("/month").text
    assert "1 monthly payment found in your statements" in page

    page = browser.post(
        "/upcoming/regular", data={"words": "THAMES WATER", "month": "2026-03"}
    ).text
    assert "1 monthly payment paid, £59" in page and "found in your statements" not in page
    assert "Thames Water" in browser.get("/month?month=2026-04").text

    save(("2026-04-02", "-61.00", "THAMES WATER"))
    page = browser.get("/month?month=2026-04").text
    assert "changed from £59.00 to <strong>£61.00" in page and "Nothing left to pay" in page

    stopped = browser.post("/upcoming/stop", data={"recurring_id": "1", "month": "2026-05"}).text
    assert "April 2026" in stopped  # May was only there for this payment
    assert "payment paid" not in stopped


@pytest.mark.usefixtures("january")
def test_a_monthly_payment_can_be_typed_in(browser: TestClient) -> None:
    payment = {"name": "Gym", "amount": "30", "day": "2026-02-01", "category": "Shopping"}
    assert browser.post("/upcoming", data=payment | {"repeats": "true"}).status_code == 400

    words = {"repeats": "true", "words": "GYM LTD"}
    assert "Stop repeating Gym" in browser.post("/upcoming", data=payment | words).text
