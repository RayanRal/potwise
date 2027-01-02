"""How the user wants to split their money by risk, and how far from that it is.

This is only arithmetic on a target the user chose. It does not say what a good target is.
"""

import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass

from app.database import PotwiseError, atomic
from app.investments.holdings import RISKS

_CLOSE = 5
"""Percentage points that may be off target before it is worth moving anything."""


@dataclass(frozen=True, slots=True)
class Share:
    risk: str
    amount: int
    percent: float
    target: int
    """Percent."""


@dataclass(frozen=True, slots=True)
class Move:
    amount: int
    source: str
    destination: str


@dataclass(frozen=True, slots=True)
class RiskSplit:
    shares: tuple[Share, ...]
    """From the highest risk to the lowest."""
    moves: tuple[Move, ...]
    """What would reach the target, or nothing when it is close enough."""


def risk_targets(connection: sqlite3.Connection) -> dict[str, int]:
    """Percent for each risk, or nothing until the user has set them."""
    return dict(connection.execute("SELECT risk, percent FROM risk_targets").fetchall())


def set_risk_targets(connection: sqlite3.Connection, targets: Mapping[str, int]) -> None:
    """Replace the targets; none at all turns the comparison off."""
    targets = {risk: percent for risk, percent in targets.items() if percent}
    if not targets.keys() <= set(RISKS) or any(percent < 0 for percent in targets.values()):
        raise PotwiseError("a risk target must be a percentage for low, medium or high")
    if targets and sum(targets.values()) != 100:
        raise PotwiseError(f"the targets add up to {sum(targets.values())}%, not 100%")
    with atomic(connection):
        connection.execute("DELETE FROM risk_targets")
        connection.executemany("INSERT INTO risk_targets VALUES (?, ?)", targets.items())


def risk_split(amounts: Mapping[str, int], targets: Mapping[str, int]) -> RiskSplit | None:
    """Compare what is held at each risk with the targets."""
    total = sum(amounts.values())
    if not targets or total <= 0 or any(amount < 0 for amount in amounts.values()):
        return None
    shares = tuple(
        Share(risk, amounts.get(risk, 0), amounts.get(risk, 0) / total * 100, targets.get(risk, 0))
        for risk in reversed(RISKS)
        if risk in amounts or risk in targets
    )
    if all(abs(share.percent - share.target) <= _CLOSE for share in shares):
        return RiskSplit(shares, ())
    extra = {share.risk: share.amount - round(total * share.target / 100) for share in shares}
    moves = []
    for source in extra:
        for destination in extra:
            amount = min(extra[source], -extra[destination])
            if amount > 0:
                moves.append(Move(amount, source, destination))
                extra[source] -= amount
                extra[destination] += amount
    return RiskSplit(shares, tuple(moves))
