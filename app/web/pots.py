"""The salary as pots: one for each bucket with a target, filled by its categories."""

from collections.abc import Sequence
from dataclasses import dataclass

from app.reports import BucketTotal, BudgetReport, SalaryBasis

_SMALLEST = 4
"""Percent of a pot below which a category has no layer of its own."""
_READABLE = 6
"""Percent of a pot that a layer needs for its name. Thinner ones take it from the others."""


@dataclass(frozen=True, slots=True)
class Layer:
    name: str
    amount: int
    height: float
    """Percent of the pot, close to its share of the amount."""


@dataclass(frozen=True, slots=True)
class Pot:
    bucket: BucketTotal
    limit: int
    room: int
    """Left after upcoming payments; negative once the target is passed."""
    layers: tuple[Layer, ...]
    """From the top down."""
    planned_height: float
    mark: float | None
    """How high the target is, in percent, when the pot holds more than that."""


def pots(report: BudgetReport, basis: SalaryBasis) -> list[Pot]:
    return [
        _pot(bucket, basis, room)
        for bucket in report.buckets
        if (room := basis.room(bucket)) is not None
    ]


def _pot(bucket: BucketTotal, basis: SalaryBasis, room: int) -> Pot:
    used = max(bucket.amount, 0)
    limit = room + bucket.amount + bucket.planned
    full = max(limit, used + bucket.planned, 1)
    return Pot(
        bucket,
        limit,
        room,
        _layers(bucket, full),
        bucket.planned / full * 100,
        limit / full * 100 if room < 0 else None,
    )


def _layers(bucket: BucketTotal, full: int) -> tuple[Layer, ...]:
    """Together they are exactly as high as the bucket's amount."""
    most = int(bucket.amount / full * 100 // _READABLE)
    parts = _parts(bucket, full, max(most - 1, 1))
    heights = _heights([amount / full * 100 for _, amount in parts])
    return tuple(
        Layer(name, amount, height) for (name, amount), height in zip(parts, heights, strict=True)
    )


def _heights(exact: Sequence[float]) -> list[float]:
    """Raise thin layers to a readable height, and lower the others in proportion."""
    total, raised = sum(exact), {i for i, height in enumerate(exact) if height < _READABLE}
    while True:
        rest = sum(height for i, height in enumerate(exact) if i not in raised)
        room = total - len(raised) * _READABLE
        if not raised or room <= 0 or not rest:
            return list(exact)
        heights = [
            _READABLE if i in raised else height * room / rest for i, height in enumerate(exact)
        ]
        too_low = {i for i, height in enumerate(heights) if height < _READABLE}
        if not too_low:
            return heights
        raised |= too_low


def _parts(bucket: BucketTotal, full: int, most: int) -> list[tuple[str, int]]:
    """Name and amount of each layer, smallest first. Together they are the bucket's amount."""
    if bucket.amount <= 0:
        return []
    large = [line for line in bucket.categories if line.amount * 100 >= full * _SMALLEST][:most]
    small = [line for line in bucket.categories if line not in large]
    rest = bucket.amount - sum(line.amount for line in large)
    if rest < 0:  # a category with more money back than spent, so the others do not fit
        return [("All together", bucket.amount)]
    parts = [(line.name, line.amount) for line in reversed(large)]
    if rest:
        parts.insert(0, (small[0].name if len(small) == 1 else f"{len(small)} smaller", rest))
    return parts
