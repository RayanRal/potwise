"""Tax, counted as negative income over the months it is for."""

from app.taxes.periods import (
    CAN_SPREAD,
    SPREAD_IDS,
    SpreadTransaction,
    clear_period,
    set_period,
    spread_transactions,
)

__all__ = [
    "CAN_SPREAD",
    "SPREAD_IDS",
    "SpreadTransaction",
    "clear_period",
    "set_period",
    "spread_transactions",
]
