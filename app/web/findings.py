"""Sentences about how a month differs from a usual one."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from app.reports import Change, Comparison
from app.web.common import money
from app.web.shops import shop_name

_REASONS = 3
_BARS = 8


@dataclass(frozen=True, slots=True)
class Reason:
    category: str
    title: str
    text: str


@dataclass(frozen=True, slots=True)
class Bar:
    category: str
    difference: int
    amount: int
    width: float
    """Percent of the longest bar."""


@dataclass(frozen=True, slots=True)
class Finding:
    title: str
    text: str
    bars: tuple[Bar, ...]
    others: int
    """How many categories changed too little to have a bar."""
    others_difference: int
    reasons: tuple[Reason, ...]


def finding(comparison: Comparison, currency: str) -> Finding:
    notable = [
        change
        for change in comparison.changes
        if abs(change.difference) >= max(comparison.usual, comparison.amount) / 100
    ]
    by_size = sorted(notable, key=lambda change: -abs(change.difference))
    shown = [change for change in comparison.changes if change in by_size[:_BARS]]
    longest = max((abs(change.difference) for change in shown), default=1)
    others = [change for change in comparison.changes if change.difference and change not in shown]
    return Finding(
        _title(comparison, currency),
        _text(comparison, currency),
        tuple(
            Bar(
                change.category,
                change.difference,
                change.amount,
                abs(change.difference) / longest * 100,
            )
            for change in shown
        ),
        len(others),
        sum(change.difference for change in others),
        tuple(_reason(change, currency, comparison.until is None) for change in by_size[:_REASONS]),
    )


def _title(comparison: Comparison, currency: str) -> str:
    you = "You spent" if comparison.until is None else "You’ve spent"
    if _is_close(comparison):
        return f"{you} about as much as usual."
    size = money(abs(comparison.difference), currency)
    title = f"{you} {size} {'more' if comparison.difference > 0 else 'less'} than usual"
    same_way = _same_way(comparison.changes, comparison.difference)
    names = [
        change.category
        for change in same_way[:2]
        if abs(change.difference) >= abs(same_way[0].difference) / 2
    ]
    covered = sum(abs(change.difference) for change in same_way[: len(names)])
    if covered * 2 < sum(abs(change.difference) for change in same_way):
        return f"{title}, across several categories."
    return f"{title}, mostly on {' and '.join(names)}."


def _text(comparison: Comparison, currency: str) -> str:
    usual, amount = money(comparison.usual, currency), money(comparison.amount, currency)
    if comparison.until is None:
        text = f"A usual month comes to {usual}; this one came to {amount}."
    else:
        day = _ordinal(comparison.until.day)
        text = f"A usual month is at {usual} by the {day}; this one is at {amount}."
    if _is_close(comparison):
        return text
    other_way = _same_way(comparison.changes, -comparison.difference)
    if other_way and abs(other_way[0].difference) * 5 >= abs(comparison.difference):
        size = money(abs(other_way[0].difference), currency)
        less = "less" if comparison.difference > 0 else "more"
        text += f" {other_way[0].category} went the other way, with {size} {less} than usual."
    return text


def _is_close(comparison: Comparison) -> bool:
    return abs(comparison.difference) * 50 <= comparison.usual


def _same_way(changes: Sequence[Change], direction: int) -> list[Change]:
    """Changes in this direction, biggest first."""
    return sorted(
        (change for change in changes if change.difference * direction > 0),
        key=lambda change: -abs(change.difference),
    )


def _reason(change: Change, currency: str, is_over: bool) -> Reason:
    name, more = change.category, change.difference > 0
    amount, usual = money(change.amount, currency), money(change.usual, currency)
    average = money(change.average, currency)
    usual_average = money(change.usual_average, currency)
    payments = f"{change.count} payment{'' if change.count == 1 else 's'}"
    largest = change.largest
    if change.amount < 0:
        title = f"{name}: more came back than went out"
        text = f"{amount.removeprefix('−')} back in total, against a usual {usual} spent."
    elif (
        more
        and largest
        and largest.amount * 5 >= change.difference * 3
        and (largest.amount >= change.usual_average * 2)
    ):
        title = f"{name}: mostly one payment"
        text = (
            f"{money(largest.amount, currency)} to {shop_name(largest.description) or 'someone'} "
            f"on {_day(largest.date)}."
        )
    elif not change.count:
        title = f"{name}: nothing {'this month' if is_over else 'yet'}"
        text = f"Usually {usual}."
    elif not change.usual_count and more:
        title = f"{name}: not in a usual month"
        text = (
            f"{payments} of {amount}." if change.count == 1 else f"{payments}, {amount} together."
        )
    elif change.count != change.usual_count and (change.count > change.usual_count) == more:
        title = f"{name}: {payments} instead of {change.usual_count}"
        text = f"{average} on average, against {usual_average} before."
    elif change.average != change.usual_average and (
        (change.average > change.usual_average) == more
    ):
        title = (
            f"{name}: {'bigger' if more else 'smaller'} payments, not {'more' if more else 'fewer'}"
        )
        text = f"{average} on average, against {usual_average} before."
    else:
        title = f"{name}: {amount} instead of {usual}"
        text = f"{payments}, less any refunds."
    return Reason(name, title, text)


def _day(day: date) -> str:
    return f"{day.day} {day:%B}"


def _ordinal(day: int) -> str:
    ending = "th" if 10 < day < 14 else {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
    return f"{day}{ending}"
