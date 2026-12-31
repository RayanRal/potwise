from dataclasses import replace
from datetime import date

import pytest

from app.reports import (
    BucketTotal,
    BudgetReport,
    CategoryTotal,
    Change,
    Comparison,
    Purchase,
    SalaryBasis,
)
from app.web.findings import finding
from app.web.pots import Pot, pots

EATING = Change("Eating out", 38600, 26200, 8, 5, 4825, 5240, None)
CONCERTS = Change("Concerts", 18000, 7000, 2, 1, 9000, 7000, None)
TRAVEL = Change("Travel", 5600, 17400, 2, 4, 2800, 4350, None)
RENT = Change("Rent", 105000, 105000, 1, 1, 105000, 105000, None)


def compare(*changes: Change, until: date | None = None) -> Comparison:
    ordered = sorted(changes, key=lambda change: -change.difference)
    return Comparison(until, ("2026-01", "2026-02", "2026-03"), tuple(ordered))


def test_says_what_drove_the_change_and_what_went_the_other_way() -> None:
    found = finding(compare(EATING, CONCERTS, TRAVEL, RENT, until=date(2026, 12, 21)), "GBP")

    assert found.title == "You’ve spent £116 more than usual, mostly on Eating out and Concerts."
    assert found.text == (
        "A usual month is at £1,556 by the 21st; this one is at £1,672. "
        "Travel went the other way, with £118 less than usual."
    )
    assert [(bar.category, bar.difference) for bar in found.bars] == [
        ("Eating out", 12400),
        ("Concerts", 11000),
        ("Travel", -11800),
    ]
    assert found.others == 0


def test_small_differences_are_not_news() -> None:
    small = replace(EATING, amount=26900)

    found = finding(compare(RENT, small), "GBP")

    assert found.title == "You spent about as much as usual."
    assert (found.bars, found.reasons, found.others, found.others_difference) == ((), (), 1, 700)


def test_many_even_changes_are_not_put_down_to_two() -> None:
    changes = [replace(CONCERTS, category=f"Category {number}") for number in range(6)]

    assert finding(compare(*changes), "GBP").title.endswith("usual, across several categories.")


@pytest.mark.parametrize(
    ("change", "title", "text"),
    [
        (EATING, "8 payments instead of 5", "£48 on average, against £52 before."),
        (
            replace(CONCERTS, largest=Purchase(date(2026, 4, 2), "Hall", 15000)),
            "mostly one payment",
            "£150 to Hall on 2 April.",
        ),
        (replace(TRAVEL, amount=0, count=0, average=0), "nothing this month", "Usually £174."),
        (
            replace(CONCERTS, usual=0, usual_count=0, count=1),
            "not in a usual",
            "1 payment of £180.",
        ),
        (replace(TRAVEL, amount=-3000), "more came back", "£30 back in total"),
        (replace(EATING, usual=0, usual_count=0), "not in a usual month", "8 payments, £386"),
        (replace(EATING, count=5, average=7720), "bigger payments, not more", "£77 on average"),
        (replace(TRAVEL, count=4), "smaller payments, not fewer", "£28 on average"),
        (replace(TRAVEL, count=5, average=5000), "£56 instead of £174", "less any refunds"),
    ],
)
def test_reasons(change: Change, title: str, text: str) -> None:
    (reason,) = finding(compare(change), "GBP").reasons

    assert title in reason.title and text in reason.text


def fill(*lines: tuple[str, int], kind: str = "spending", planned: int = 0) -> Pot:
    categories = tuple(CategoryTotal(name, amount) for name, amount in lines)
    total = sum(amount for _, amount in lines)
    bucket = BucketTotal("Pot", kind, 50, total, categories, planned)
    report = BudgetReport("GBP", 2000, (bucket,), 0, 0, 0, (), ())
    return pots(report, SalaryBasis("2026-01", 2000))[0]


def test_pot_is_filled_to_scale_and_small_categories_share_a_layer() -> None:
    pot = fill(("Rent", 500), ("Phone", 30), ("Fees", 20), planned=100)

    assert (pot.limit, pot.room, pot.mark, pot.planned_height) == (1000, 350, None, 10)
    assert [(layer.name, layer.height) for layer in pot.layers] == [("2 smaller", 6), ("Rent", 49)]


def test_thin_layers_stay_readable_without_changing_how_full_a_pot_is() -> None:
    pot = fill(("Rent", 300), *((f"Bill {n}", 45) for n in range(6)))

    assert sum(layer.height for layer in pot.layers) == pytest.approx(57)
    assert min(layer.height for layer in pot.layers) >= 6
    assert sum(layer.amount for layer in pot.layers) == 570


def test_pot_that_is_too_full_marks_its_limit() -> None:
    pot = fill(("Rent", 1500), planned=500)

    assert (pot.room, pot.mark, pot.planned_height) == (-1000, 50, 25)
    assert pot.layers[0].height == 75


def test_pot_with_money_taken_back_out() -> None:
    assert fill(("Fund", 600), ("Account", -200), kind="saving").layers[0].name == "All together"
    empty = fill(("Fund", 100), ("Account", -200), kind="saving")
    assert (empty.layers, empty.room) == ((), 1100)
