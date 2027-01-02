"""Payments that repeat every month, such as rent, and finding them in the statements.

Nothing is stored about which payment was found. It is worked out from the statements each
time, so importing, sorting or deleting something can never leave it out of date.
"""

import re
import sqlite3
from calendar import monthrange
from collections import defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from statistics import mode

from app.classify import Rule, suggest_pattern
from app.classify.rules import TEXT
from app.database import PotwiseError, atomic
from app.planning.payments import PlannedPayment, check_payment, spending_categories

_DAYS_AWAY = 10
"""How far from its day a payment may be. Under half a month, so two months never compete."""
_TIMES = 3
"""How many payments in a row make a habit."""
_GAPS = range(25, 37)
_REFERENCE = re.compile(r"\*(?=\S*\d).*")


@dataclass(frozen=True, slots=True)
class Recurring:
    first: date
    day: int
    """Of the month. Shorter months use their last day."""
    name: str
    category: str
    amount: int
    words: str
    """What the statement says, matched as whole words."""


@dataclass(frozen=True, slots=True)
class Paid:
    transaction_id: int
    date: date
    amount: int


@dataclass(frozen=True, slots=True)
class Expected:
    """One month's payment."""

    recurring_id: int
    date: date
    name: str
    category: str
    amount: int
    """What was paid the time before or, at first, what the user entered."""
    paid: Paid | None
    is_late: bool
    """The statements have reached its day without it."""
    is_missed: bool
    """They have gone so far past its day that it is not coming, so it no longer counts."""

    def is_due(self) -> bool:
        return self.paid is None and not self.is_missed


@dataclass(frozen=True, slots=True)
class _Outgoing:
    id: int
    account_id: int
    date: date
    amount: int
    text: str


def add_recurring(connection: sqlite3.Connection, payment: PlannedPayment, words: str = "") -> None:
    """Repeat a payment every month from its date on. The words are its name unless given."""
    name, category = check_payment(connection, payment)
    words = " ".join(words.split())
    if not words and _account(connection, name) is None:
        raise PotwiseError(
            f"no statement mentions “{name}”; enter the words your bank uses for it, "
            "so that Potwise can tell when it is paid"
        )
    _insert(
        connection, payment.date, payment.date.day, name, category, payment.amount, words or name
    )


def remove_recurring(connection: sqlite3.Connection, recurring_id: int) -> None:
    connection.execute("DELETE FROM recurring_payments WHERE id = ?", (recurring_id,))


def first_recurring_month(connection: sqlite3.Connection) -> str | None:
    found: str | None = connection.execute(
        "SELECT substr(min(first_date), 1, 7) FROM recurring_payments"
    ).fetchone()[0]
    return found


def expected_payments(
    connection: sqlite3.Connection, currency: str, last_month: str
) -> list[Expected]:
    """Every monthly payment from its start to the end of this month, earliest first."""
    saved = _saved(connection)
    if not saved:
        return []
    start = min(item.first for item in saved.values()) - timedelta(days=_DAYS_AWAY)
    outgoing = _outgoing(connection, currency, start)
    found = {}
    for recurring_id, item in saved.items():
        pattern = Rule(item.words, item.category).compiled()
        found[recurring_id] = [row for row in outgoing if pattern.search(row.text)]
    reached = _last_days(connection)
    accounts = _accounts(connection)
    amounts = {recurring_id: item.amount for recurring_id, item in saved.items()}
    used: set[int] = set()
    expected = []
    for month in _months(min(f"{item.first:%Y-%m}" for item in saved.values()), last_month):
        days = {
            recurring_id: day
            for recurring_id, item in saved.items()
            if (day := _day_in(month, item.day)) >= item.first
        }
        paid = _match(days, amounts, found, used)
        for recurring_id, day in days.items():
            payment = paid.get(recurring_id)
            if found[recurring_id]:
                accounts[recurring_id] = found[recurring_id][-1].account_id
            last = reached.get(accounts[recurring_id] or 0, max(reached.values(), default=None))
            expected.append(
                Expected(
                    recurring_id,
                    day,
                    saved[recurring_id].name,
                    saved[recurring_id].category,
                    amounts[recurring_id],
                    payment,
                    payment is None and last is not None and last >= day,
                    payment is None
                    and last is not None
                    and last > day + timedelta(days=_DAYS_AWAY),
                )
            )
            if payment:
                amounts[recurring_id] = payment.amount
    return sorted(expected, key=lambda item: (item.date, item.recurring_id))


def regular_payments(connection: sqlite3.Connection, currency: str) -> list[Recurring]:
    """Monthly payments in the statements that the user has not added yet, largest first.

    The name is the bank's own text.
    """
    allowed = spending_categories(connection)
    groups = defaultdict(list)
    for row in connection.execute(
        f"SELECT t.date, t.amount_minor, t.description, {TEXT} AS text, t.account_id, "  # noqa: S608
        "c.name AS category FROM transactions t "
        "JOIN accounts a ON a.id = t.account_id "
        "JOIN classifications k ON k.transaction_id = t.id "
        "JOIN categories c ON c.id = k.category_id "
        "WHERE t.amount_minor < 0 AND a.currency = ? AND NOT k.one_off "
        "AND t.date > (SELECT date(max(date), '-7 months') FROM transactions) "
        "ORDER BY t.date, t.id",
        (currency,),
    ):
        text = _REFERENCE.sub("", row["description"]).strip()
        if row["category"] in allowed and text:
            groups[suggest_pattern(text)].append(row)
    last_day = _last_days(connection)
    known = [
        (Rule(item.words, item.category).compiled(), item.amount)
        for item in _saved(connection).values()
    ]
    regular = []
    for words, rows in groups.items():
        days = [date.fromisoformat(row["date"]) for row in rows]
        latest, amount = rows[-1], -rows[-1]["amount_minor"]
        if (
            _is_monthly(days, [-row["amount_minor"] for row in rows])
            and (last_day[latest["account_id"]] - days[-1]).days <= _GAPS[-1] + _DAYS_AWAY
            and Rule(words, latest["category"]).compiled().search(latest["text"])
            and not any(
                pattern.search(latest["text"]) and _is_similar(amount, other)
                for pattern, other in known
            )
        ):
            day = mode(item.day for item in days)
            first = _nearest(days[-1], day)
            regular.append(
                Recurring(first, day, latest["description"], latest["category"], amount, words)
            )
    return sorted(regular, key=lambda item: -item.amount)


def add_regular(connection: sqlite3.Connection, payments: Sequence[Recurring]) -> None:
    """Add payments that regular_payments found. They start with the one already paid."""
    with atomic(connection):
        for item in payments:
            planned = PlannedPayment(item.first, item.name, item.category, item.amount)
            name, category = check_payment(connection, planned)
            _insert(connection, item.first, item.day, name, category, item.amount, item.words)


def _insert(
    connection: sqlite3.Connection,
    first: date,
    day: int,
    name: str,
    category: int,
    amount: int,
    words: str,
) -> None:
    connection.execute(
        "INSERT INTO recurring_payments "
        "(first_date, day, name, category_id, amount_minor, words, account_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (first.isoformat(), day, name, category, amount, words, _account(connection, words)),
    )


def _account(connection: sqlite3.Connection, words: str) -> int | None:
    """The account that last paid something with these words."""
    pattern = Rule(words, "").compiled()
    for row in connection.execute(
        f"SELECT t.account_id, {TEXT} AS text FROM transactions t "  # noqa: S608
        "WHERE t.amount_minor < 0 ORDER BY t.date DESC, t.id DESC"
    ):
        if pattern.search(row["text"]):
            account: int = row["account_id"]
            return account
    return None


def _accounts(connection: sqlite3.Connection) -> dict[int, int | None]:
    return dict(connection.execute("SELECT id, account_id FROM recurring_payments").fetchall())


def _last_days(connection: sqlite3.Connection) -> dict[int, date]:
    """How far the statements of each account go."""
    return {
        row["account_id"]: date.fromisoformat(row["last"])
        for row in connection.execute(
            "SELECT account_id, max(date) AS last FROM transactions GROUP BY account_id"
        )
    }


def _saved(connection: sqlite3.Connection) -> dict[int, Recurring]:
    return {
        row["id"]: Recurring(
            date.fromisoformat(row["first_date"]),
            row["day"],
            row["name"],
            row["category"],
            row["amount_minor"],
            row["words"],
        )
        for row in connection.execute(
            "SELECT r.*, c.name AS category FROM recurring_payments r "
            "JOIN categories c ON c.id = r.category_id ORDER BY r.id"
        )
    }


def _outgoing(connection: sqlite3.Connection, currency: str, start: date) -> list[_Outgoing]:
    return [
        _Outgoing(
            row["id"],
            row["account_id"],
            date.fromisoformat(row["date"]),
            -row["amount_minor"],
            row["text"],
        )
        for row in connection.execute(
            f"SELECT t.id, t.account_id, t.date, t.amount_minor, {TEXT} AS text "  # noqa: S608
            "FROM transactions t JOIN accounts a ON a.id = t.account_id "
            "WHERE t.amount_minor < 0 AND a.currency = ? AND t.date >= ? "
            "AND t.id NOT IN (SELECT out_id FROM transfers) ORDER BY t.date, t.id",
            (currency, start.isoformat()),
        )
    ]


def _match(
    days: dict[int, date],
    amounts: dict[int, int],
    found: dict[int, list[_Outgoing]],
    used: set[int],
) -> dict[int, Paid]:
    """Give each payment the closest transaction, by amount and then by day."""
    pairs = sorted(
        (abs(row.amount - amounts[key]) / amounts[key], abs((row.date - day).days), key, row.id)
        for key, day in days.items()
        for row in found[key]
        if abs((row.date - day).days) <= _DAYS_AWAY and _is_similar(row.amount, amounts[key])
    )
    rows = {row.id: row for candidates in found.values() for row in candidates}
    paid: dict[int, Paid] = {}
    for _, _, key, row_id in pairs:
        if key not in paid and row_id not in used:
            used.add(row_id)
            paid[key] = Paid(row_id, rows[row_id].date, rows[row_id].amount)
    return paid


def _is_similar(amount: int, other: int) -> bool:
    """A price may change, but something far from it is another purchase in the same place."""
    return other <= amount * 2 and amount <= other * 2


def _is_monthly(days: Sequence[date], amounts: Sequence[int]) -> bool:
    last_days, last_amounts = days[-_TIMES:], amounts[-_TIMES:]
    return (
        len(last_days) == _TIMES
        and all(
            (after - before).days in _GAPS
            for before, after in zip(last_days, last_days[1:], strict=False)
        )
        and max(last_amounts) * 5 <= min(last_amounts) * 6
    )


def _day_in(month: str, day: int) -> date:
    year, number = map(int, month.split("-"))
    return date(year, number, min(day, monthrange(year, number)[1]))


def _nearest(paid: date, day: int) -> date:
    """The closest time this day of the month came around."""
    around = (paid - timedelta(days=15), paid, paid + timedelta(days=15))
    return min((_day_in(f"{near:%Y-%m}", day) for near in around), key=lambda d: abs(d - paid))


def _months(first: str, last: str) -> Iterator[str]:
    year, month = map(int, first.split("-"))
    while (current := f"{year:04}-{month:02}") <= last:
        yield current
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
