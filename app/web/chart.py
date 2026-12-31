"""Positions for stacked column charts, drawn by the template as SVG."""

from collections.abc import Sequence
from dataclasses import dataclass

from app.reports import BudgetReport
from app.web.common import month_name

WIDTH, HEIGHT = 880, 260
LEFT, TOP, BOTTOM = 76, 12, 28
BAR, GAP, RADIUS = 24, 2, 4


@dataclass(frozen=True, slots=True)
class Segment:
    series: int
    path: str


@dataclass(frozen=True, slots=True)
class Column:
    title: str
    label: str
    amounts: tuple[tuple[str, int], ...]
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
    series: tuple[tuple[int, str], ...]
    """Colour number and name of each series that is ever drawn."""
    columns: tuple[Column, ...]
    ticks: tuple[Tick, ...]


def spending_chart(months: Sequence[str], reports: Sequence[BudgetReport]) -> Chart | None:
    """Stack the spending buckets for each month, or return None if nothing was spent."""
    return stacked_chart(
        [(month_name(month), month_name(month, "%b")) for month in months],
        [
            [(bucket.name, bucket.amount) for bucket in report.buckets if bucket.kind == "spending"]
            for report in reports
        ],
    )


def stacked_chart(
    names: Sequence[tuple[str, str]], stacks: Sequence[Sequence[tuple[str, int]]]
) -> Chart | None:
    """One column for each (title, short label), or None if there is nothing to draw.

    Every stack has the same series in the same order. Negative amounts are not drawn.
    """
    highest = max((sum(max(amount, 0) for _, amount in stack) for stack in stacks), default=0)
    if highest == 0:
        return None

    step = _step(highest)
    top_value = step * -(-highest // step)
    floor = HEIGHT - BOTTOM
    scale = (floor - TOP) / top_value
    slot = (WIDTH - LEFT) / len(names)

    columns = []
    for index, ((title, label), stack) in enumerate(zip(names, stacks, strict=True)):
        x = LEFT + slot * index
        bar_x = x + (slot - BAR) / 2
        base = float(floor)
        visible = [(series, amount) for series, (_, amount) in enumerate(stack) if amount > 0]
        segments = []
        for place, (series, amount) in enumerate(visible):
            top = base - amount * scale
            is_last = place == len(visible) - 1
            segments.append(
                Segment(series, _bar(bar_x, top if is_last else top + GAP, base, is_last))
            )
            base = top
        columns.append(Column(title, label, tuple(stack), x, x + slot / 2, slot, tuple(segments)))

    ticks = tuple(
        Tick(floor - value * scale, value) for value in range(0, int(top_value) + 1, step)
    )
    series_drawn = {segment.series for column in columns for segment in column.segments}
    legend = tuple((place, stacks[0][place][0]) for place in sorted(series_drawn))
    return Chart(legend, tuple(columns), ticks)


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
