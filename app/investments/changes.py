"""Why the total changed between two snapshots: money added, or growth."""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from app.investments.holdings import EVERYDAY, SavedHolding
from app.investments.snapshots import Snapshot, convert


@dataclass(frozen=True, slots=True)
class Change:
    since: date
    until: date
    total: int
    everyday: int
    """What stayed in, or came out of, current accounts, cards and cash."""
    moved: int
    """Put into investments from the bank accounts, less what was taken out."""
    elsewhere: int
    """Added to investments from anywhere else, as typed in by the user."""
    invested_before: int
    new: tuple[str, ...]
    """Investments missing from the earlier snapshot. Their whole value is part of the change."""

    def added(self) -> int:
        return self.everyday + self.moved + self.elsewhere

    def growth(self) -> int:
        """Everything the user did not add: markets, interest, fees and exchange rates."""
        return self.total - self.added()

    def growth_percent(self) -> float | None:
        """Growth of the invested money, as if new money arrived halfway through."""
        invested = self.invested_before + (self.moved + self.elsewhere) / 2
        return self.growth() / invested * 100 if invested > 0 else None


def explain_change(
    before: Snapshot,
    after: Snapshot,
    held: Sequence[SavedHolding],
    counted: Collection[int],
    moved: int,
) -> Change:
    everyday = elsewhere = invested_before = 0
    new = []
    has_investments = False
    for item in held:
        if item.id not in counted or not (item.id in before.values or item.id in after.values):
            continue
        currency = item.holding.currency
        rate: Decimal | None = after.rates.get(currency, before.rates.get(currency))
        if item.holding.kind in EVERYDAY:
            # In its own currency, so that a new exchange rate is not taken for new money.
            difference = after.amounts.get(item.id, 0) - before.amounts.get(item.id, 0)
            everyday += convert(difference, rate)
            continue
        has_investments = True
        invested_before += before.values.get(item.id, 0)
        elsewhere += convert(after.added.get(item.id, 0), rate)
        if item.id not in before.values and item.id not in after.added:
            new.append(item.holding.label())
    return Change(
        since=before.date,
        until=after.date,
        total=after.total(counted) - before.total(counted),
        everyday=everyday,
        moved=moved if has_investments else 0,
        elsewhere=elsewhere,
        invested_before=invested_before,
        new=tuple(new),
    )
