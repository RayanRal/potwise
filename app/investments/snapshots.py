"""What every holding was worth on a day, as typed in by the user."""

import sqlite3
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from app.database import PotwiseError, atomic
from app.investments.holdings import CREDIT, CURRENT, holdings

_EARLIEST = date(2000, 1, 1)


@dataclass(frozen=True, slots=True)
class Snapshot:
    date: date
    amounts: Mapping[int, int]
    """Minor units in each holding's own currency, by holding ID. Holdings not held are absent."""
    values: Mapping[int, int]
    """The same amounts in the currency that reports use."""
    rates: Mapping[str, Decimal]
    """What one unit of each foreign currency was worth."""

    def total(self, counted: Collection[int]) -> int:
        """The value of these holdings together."""
        return sum(value for holding, value in self.values.items() if holding in counted)


def snapshots(connection: sqlite3.Connection) -> list[Snapshot]:
    """Every snapshot, newest first."""
    found = []
    for saved in connection.execute("SELECT id, date FROM snapshots ORDER BY date DESC").fetchall():
        rates = {
            row["currency"]: Decimal(row["rate"])
            for row in connection.execute(
                "SELECT currency, rate FROM snapshot_rates WHERE snapshot_id = ?", (saved["id"],)
            )
        }
        rows = connection.execute(
            "SELECT s.holding_id, s.amount_minor, h.currency FROM snapshot_amounts s "
            "JOIN holdings h ON h.id = s.holding_id WHERE s.snapshot_id = ?",
            (saved["id"],),
        ).fetchall()
        found.append(
            Snapshot(
                date.fromisoformat(saved["date"]),
                {row["holding_id"]: row["amount_minor"] for row in rows},
                {
                    row["holding_id"]: _convert(row["amount_minor"], rates.get(row["currency"]))
                    for row in rows
                },
                rates,
            )
        )
    return found


def save_snapshot(
    connection: sqlite3.Connection,
    day: date,
    amounts: Mapping[int, int],
    rates: Mapping[str, Decimal],
    base_currency: str,
    replaces: date | None = None,
) -> None:
    """Save the amounts for a day. To correct a snapshot, give its old date as `replaces`."""
    check_day(day)
    if not amounts:
        raise PotwiseError("a snapshot needs at least one amount")
    held = {item.id: item.holding for item in holdings(connection)}
    if amounts.keys() - held.keys():
        raise PotwiseError("there is no such holding")
    for holding_id, amount in amounts.items():
        holding = held[holding_id]
        if holding.kind == CREDIT and amount > 0:
            raise PotwiseError(f"{holding.label()}: enter what you owe with a minus, like -250")
        if holding.kind not in (CREDIT, CURRENT) and amount < 0:
            raise PotwiseError(f"{holding.label()}: the amount cannot be negative")
    needed = {held[holding_id].currency for holding_id in amounts} - {base_currency}
    for currency in sorted(needed):
        if rates.get(currency, Decimal(0)) <= 0:
            raise PotwiseError(f"{currency} needs an exchange rate above zero")

    with atomic(connection):
        if replaces:
            delete_snapshot(connection, replaces)
        if connection.execute("SELECT 1 FROM snapshots WHERE date = ?", (str(day),)).fetchone():
            raise PotwiseError(f"there is already a snapshot for {day}; open it to change it")
        snapshot_id = connection.execute(
            "INSERT INTO snapshots (date) VALUES (?)", (str(day),)
        ).lastrowid
        connection.executemany(
            "INSERT INTO snapshot_rates (snapshot_id, currency, rate) VALUES (?, ?, ?)",
            [(snapshot_id, currency, str(rates[currency])) for currency in sorted(needed)],
        )
        connection.executemany(
            "INSERT INTO snapshot_amounts (snapshot_id, holding_id, amount_minor) VALUES (?, ?, ?)",
            [(snapshot_id, holding, amount) for holding, amount in amounts.items()],
        )


def check_day(day: date) -> None:
    if not _EARLIEST <= day <= date.today():
        raise PotwiseError(f"{day} must be between {_EARLIEST} and today")


def delete_snapshot(connection: sqlite3.Connection, day: date) -> None:
    with atomic(connection):
        for table in ("snapshot_amounts", "snapshot_rates"):
            connection.execute(
                f"DELETE FROM {table} WHERE snapshot_id = "  # noqa: S608 - fixed names
                "(SELECT id FROM snapshots WHERE date = ?)",
                (str(day),),
            )
        connection.execute("DELETE FROM snapshots WHERE date = ?", (str(day),))


def _convert(amount: int, rate: Decimal | None) -> int:
    if rate is None:
        return amount
    return int((amount * rate).to_integral_value(ROUND_HALF_UP))
