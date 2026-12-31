"""The salary as pots: one for each bucket with a target, filled by its categories."""

from dataclasses import dataclass

from app.reports import BucketTotal, BudgetReport, SalaryBasis

_SMALLEST = 4
"""Percent of a pot below which a category has no layer of its own, as its name would not fit."""


@dataclass(frozen=True, slots=True)
class Layer:
    name: str
    amount: int
    height: float
    """Percent of the pot."""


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
        tuple(Layer(name, amount, amount / full * 100) for name, amount in _parts(bucket, full)),
        bucket.planned / full * 100,
        limit / full * 100 if room < 0 else None,
    )


def _parts(bucket: BucketTotal, full: int) -> list[tuple[str, int]]:
    """Name and amount of each layer, smallest first. Together they are the bucket's amount."""
    if bucket.amount <= 0:
        return []
    large = [line for line in bucket.categories if line.amount * 100 >= full * _SMALLEST]
    small = [line for line in bucket.categories if line not in large]
    rest = bucket.amount - sum(line.amount for line in large)
    if rest < 0:  # a category with more money back than spent, so the others do not fit
        return [("All together", bucket.amount)]
    parts = [(line.name, line.amount) for line in reversed(large)]
    if rest:
        parts.insert(0, (small[0].name if len(small) == 1 else f"{len(small)} smaller", rest))
    return parts
