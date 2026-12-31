"""Positions for the stacked monthly spending chart, drawn by the template as SVG."""

from collections.abc import Sequence
from dataclasses import dataclass

from app.reports import BudgetReport

WIDTH, HEIGHT = 880, 260
LEFT, TOP, BOTTOM = 56, 12, 28
BAR, GAP, RADIUS = 24, 2, 4


@dataclass(frozen=True, slots=True)
class Segment:
    series: int
    label: str
    path: str


@dataclass(frozen=True, slots=True)
class Column:
    month: str
    x: float
    centre: float
    width: float
    segments: tuple[Segment, ...]


@dataclass(frozen=True, slots=True)
class Tick:
    y: float
    amount: int


@dataclass(frozen=True, slots=True)
class Chart:
    series: tuple[str, ...]
    columns: tuple[Column, ...]
    ticks: tuple[Tick, ...]


def spending_chart(months: Sequence[str], reports: Sequence[BudgetReport]) -> Chart | None:
    """Stack the spending buckets for each month, or return None if nothing was spent."""
    stacks = [
        [
            (bucket.name, max(bucket.amount, 0))
            for bucket in report.buckets
            if bucket.kind == "spending"
        ]
        for report in reports
    ]
    highest = max((sum(amount for _, amount in stack) for stack in stacks), default=0)
    if highest == 0:
        return None

    step = _step(highest)
    top_value = step * -(-highest // step)
    floor = HEIGHT - BOTTOM
    scale = (floor - TOP) / top_value
    slot = (WIDTH - LEFT) / len(months)

    columns = []
    for index, (month, stack) in enumerate(zip(months, stacks, strict=True)):
        x = LEFT + slot * index
        bar_x = x + (slot - BAR) / 2
        base = float(floor)
        visible = [(series, name, amount) for series, (name, amount) in enumerate(stack) if amount]
        segments = []
        for place, (series, name, amount) in enumerate(visible):
            top = base - amount * scale
            is_last = place == len(visible) - 1
            segments.append(
                Segment(series, name, _bar(bar_x, top if is_last else top + GAP, base, is_last))
            )
            base = top
        columns.append(Column(month, x, x + slot / 2, slot, tuple(segments)))

    ticks = tuple(
        Tick(floor - value * scale, value) for value in range(0, int(top_value) + 1, step)
    )
    return Chart(tuple(name for name, _ in stacks[0]), tuple(columns), ticks)


def _step(highest: int) -> int:
    """A round gap between gridlines that gives at most five of them."""
    size = 100
    while True:
        for factor in (1, 2, 5):
            if highest <= size * factor * 5:
                return size * factor
        size *= 10


def _bar(x: float, top: float, bottom: float, rounded: bool) -> str:
    top = min(top, bottom - 0.5)
    r = min(RADIUS, bottom - top) if rounded else 0
    return (
        f"M{x:.1f} {bottom:.1f}V{top + r:.1f}q0 {-r:.1f} {r:.1f} {-r:.1f}"
        f"H{x + BAR - r:.1f}q{r:.1f} 0 {r:.1f} {r:.1f}V{bottom:.1f}Z"
    )
