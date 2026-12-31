"""What the user holds and where. How much it is worth is kept in snapshots."""

import re
import sqlite3
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal

from app.database import PotwiseError, atomic

DEPOSIT = "Deposit"
PENSION = "Pension"
CREDIT = "Credit"
CURRENT = "Current"
CASH = "Cash"
EVERYDAY = (CURRENT, CREDIT, CASH)
"""Money to live on. It changes because of income and spending, not because it grows."""
KINDS = (CURRENT, CREDIT, DEPOSIT, "Shares", "Bonds", CASH, "Crypto", PENSION, "Other")
RISKS = ("Low", "Medium", "High")


@dataclass(frozen=True, slots=True)
class Holding:
    company: str
    kind: str
    currency: str
    risk: str | None = None
    name: str = ""
    """A fund, a ticker or anything that tells it apart. Only a label."""
    aer: Decimal | None = None
    """Yearly interest in percent. Like the dates, only for deposits."""
    starts: date | None = None
    ends: date | None = None
    note: str = ""
    counts: bool = True
    """Whether it is part of the total. Pensions usually are not."""
    account_id: int | None = None
    """The imported account that this is, if any, so that it is not counted twice."""

    def label(self) -> str:
        return f"{self.company} · {self.name}" if self.name else self.company


@dataclass(frozen=True, slots=True)
class SavedHolding:
    id: int
    holding: Holding


def holdings(connection: sqlite3.Connection) -> list[SavedHolding]:
    rows = connection.execute("SELECT * FROM holdings ORDER BY id")
    return [
        SavedHolding(
            row["id"],
            Holding(
                company=row["company"],
                kind=row["kind"],
                currency=row["currency"],
                risk=row["risk"],
                name=row["name"],
                aer=Decimal(row["aer"]) if row["aer"] else None,
                starts=date.fromisoformat(row["starts"]) if row["starts"] else None,
                ends=date.fromisoformat(row["ends"]) if row["ends"] else None,
                note=row["note"],
                counts=bool(row["counts"]),
                account_id=row["account_id"],
            ),
        )
        for row in rows
    ]


def add_holding(connection: sqlite3.Connection, holding: Holding) -> None:
    connection.execute(
        "INSERT INTO holdings "
        "(company, kind, currency, risk, name, aer, starts, ends, note, counts, account_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        _values(_checked(holding)),
    )


def change_holding(connection: sqlite3.Connection, holding_id: int, holding: Holding) -> None:
    holding = _checked(holding)
    with atomic(connection):
        row = connection.execute(
            "SELECT currency FROM holdings WHERE id = ?", (holding_id,)
        ).fetchone()
        if row is None:
            raise PotwiseError("there is no such holding")
        if row["currency"] != holding.currency and _is_used(connection, holding_id):
            raise PotwiseError(
                "the currency cannot change once a snapshot has an amount in it; "
                "add a new holding instead"
            )
        connection.execute(
            "UPDATE holdings SET company = ?, kind = ?, currency = ?, risk = ?, name = ?, "
            "aer = ?, starts = ?, ends = ?, note = ?, counts = ?, account_id = ? WHERE id = ?",
            (*_values(holding), holding_id),
        )


def delete_holding(connection: sqlite3.Connection, holding_id: int) -> None:
    """Delete a holding added by mistake. One with history stays, to keep old totals right."""
    with atomic(connection):
        if _is_used(connection, holding_id):
            raise PotwiseError(
                "this holding is in a snapshot; leave its amount empty in new ones instead"
            )
        connection.execute("DELETE FROM holdings WHERE id = ?", (holding_id,))


def _is_used(connection: sqlite3.Connection, holding_id: int) -> bool:
    found = connection.execute(
        "SELECT 1 FROM snapshot_amounts WHERE holding_id = ?", (holding_id,)
    ).fetchone()
    return found is not None


def _checked(holding: Holding) -> Holding:
    holding = replace(
        holding,
        company=" ".join(holding.company.split()),
        name=" ".join(holding.name.split()),
        note=" ".join(holding.note.split()),
        currency=holding.currency.strip().upper(),
    )
    if not holding.company:
        raise PotwiseError("a holding needs a company")
    if holding.kind not in KINDS:
        raise PotwiseError(f"the type must be one of {', '.join(KINDS)}")
    if holding.risk is not None and holding.risk not in RISKS:
        raise PotwiseError(f"the risk must be one of {', '.join(RISKS)}")
    if not re.fullmatch(r"[A-Z]{3}", holding.currency):
        raise PotwiseError(f"{holding.currency!r} is not a currency code like GBP")
    if holding.kind != DEPOSIT and (holding.aer is not None or holding.starts or holding.ends):
        raise PotwiseError("only a deposit has an interest rate and dates")
    if holding.aer is not None and not 0 <= holding.aer <= 100:
        raise PotwiseError("the interest rate must be between 0 and 100 percent")
    if holding.starts and holding.ends and holding.ends < holding.starts:
        raise PotwiseError("the end date is before the start date")
    return holding


def _values(holding: Holding) -> tuple[str | int | None, ...]:
    return (
        holding.company,
        holding.kind,
        holding.currency,
        holding.risk,
        holding.name,
        None if holding.aer is None else str(holding.aer),
        holding.starts.isoformat() if holding.starts else None,
        holding.ends.isoformat() if holding.ends else None,
        holding.note,
        int(holding.counts),
        holding.account_id,
    )
