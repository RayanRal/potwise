"""The SQLite file holding all of the user's data. It lives outside the repo."""

import os
import sqlite3
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

# Amounts are whole minor units (pence), so sums are exact.
_LEDGER_TABLES = """
CREATE TABLE accounts (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    currency TEXT NOT NULL
);
CREATE TABLE account_numbers (
    fingerprint TEXT PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES accounts(id)
);
CREATE TABLE imports (
    id INTEGER PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES accounts(id),
    source TEXT NOT NULL,
    file_name TEXT NOT NULL,
    imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE transactions (
    id INTEGER PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES accounts(id),
    import_id INTEGER NOT NULL REFERENCES imports(id),
    date TEXT NOT NULL,
    amount_minor INTEGER NOT NULL,
    description TEXT NOT NULL,
    details TEXT NOT NULL,
    bank_id TEXT,
    balance_minor INTEGER,
    original_amount TEXT
);
CREATE INDEX transactions_by_account ON transactions(account_id, date);
CREATE INDEX transactions_by_amount ON transactions(amount_minor, date);
CREATE TABLE transfers (
    out_id INTEGER NOT NULL UNIQUE REFERENCES transactions(id),
    in_id INTEGER NOT NULL UNIQUE REFERENCES transactions(id)
);
CREATE TABLE rejected_transfers (
    out_id INTEGER NOT NULL REFERENCES transactions(id),
    in_id INTEGER NOT NULL REFERENCES transactions(id),
    PRIMARY KEY (out_id, in_id)
);
"""

_CLASSIFICATION_TABLES = """
CREATE TABLE buckets (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    kind TEXT NOT NULL CHECK (kind IN ('spending', 'saving', 'income', 'ignored')),
    target_percent INTEGER CHECK (target_percent BETWEEN 0 AND 100)
);
CREATE TABLE categories (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    bucket_id INTEGER NOT NULL REFERENCES buckets(id),
    is_salary INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE rules (
    id INTEGER PRIMARY KEY,
    position INTEGER NOT NULL,
    pattern TEXT NOT NULL,
    is_regex INTEGER NOT NULL,
    category_id INTEGER NOT NULL REFERENCES categories(id),
    one_off INTEGER NOT NULL,
    direction TEXT CHECK (direction IN ('in', 'out')),
    date_from TEXT,
    date_to TEXT
);
CREATE TABLE classifications (
    transaction_id INTEGER PRIMARY KEY REFERENCES transactions(id),
    category_id INTEGER NOT NULL REFERENCES categories(id),
    one_off INTEGER NOT NULL,
    rule_id INTEGER REFERENCES rules(id)
);
"""

_PLANNING_TABLES = """
CREATE TABLE planned_payments (
    id INTEGER PRIMARY KEY,
    date TEXT NOT NULL,
    name TEXT NOT NULL,
    category_id INTEGER NOT NULL REFERENCES categories(id),
    amount_minor INTEGER NOT NULL CHECK (amount_minor > 0)
);
"""

# Months are written "2026-04", and both ends are included.
_PERIOD_TABLES = """
CREATE TABLE covered_periods (
    transaction_id INTEGER PRIMARY KEY REFERENCES transactions(id),
    first_month TEXT NOT NULL,
    last_month TEXT NOT NULL CHECK (last_month >= first_month)
);
"""

_INVESTMENT_TABLES = """
CREATE TABLE holdings (
    id INTEGER PRIMARY KEY,
    company TEXT NOT NULL,
    kind TEXT NOT NULL,
    currency TEXT NOT NULL,
    risk TEXT,
    name TEXT NOT NULL,
    aer TEXT,
    starts TEXT,
    ends TEXT
);
CREATE TABLE snapshots (
    id INTEGER PRIMARY KEY,
    date TEXT NOT NULL UNIQUE
);
CREATE TABLE snapshot_rates (
    snapshot_id INTEGER NOT NULL REFERENCES snapshots(id),
    currency TEXT NOT NULL,
    rate TEXT NOT NULL,
    PRIMARY KEY (snapshot_id, currency)
);
CREATE TABLE snapshot_amounts (
    snapshot_id INTEGER NOT NULL REFERENCES snapshots(id),
    holding_id INTEGER NOT NULL REFERENCES holdings(id),
    amount_minor INTEGER NOT NULL CHECK (amount_minor >= 0),
    PRIMARY KEY (snapshot_id, holding_id)
);
"""

# Credit cards need amounts below zero, which means making that table again.
_TOTALS_TABLES = """
ALTER TABLE holdings ADD COLUMN note TEXT NOT NULL DEFAULT '';
ALTER TABLE holdings ADD COLUMN counts INTEGER NOT NULL DEFAULT 1;
UPDATE holdings SET counts = 0 WHERE kind = 'Pension';
CREATE TABLE new_snapshot_amounts (
    snapshot_id INTEGER NOT NULL REFERENCES snapshots(id),
    holding_id INTEGER NOT NULL REFERENCES holdings(id),
    amount_minor INTEGER NOT NULL,
    PRIMARY KEY (snapshot_id, holding_id)
);
INSERT INTO new_snapshot_amounts SELECT snapshot_id, holding_id, amount_minor FROM snapshot_amounts;
DROP TABLE snapshot_amounts;
ALTER TABLE new_snapshot_amounts RENAME TO snapshot_amounts;
CREATE TABLE earlier_totals (
    date TEXT PRIMARY KEY,
    total_minor INTEGER NOT NULL
);
CREATE TABLE yearly_goal (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    percent TEXT NOT NULL,
    minimum_minor INTEGER
);
INSERT INTO yearly_goal VALUES (1, '4', NULL);
"""

_GROWTH_TABLES = """
ALTER TABLE snapshot_amounts ADD COLUMN added_minor INTEGER NOT NULL DEFAULT 0;
ALTER TABLE yearly_goal ADD COLUMN from_spending INTEGER NOT NULL DEFAULT 1;
UPDATE yearly_goal SET from_spending = minimum_minor IS NULL;
CREATE TABLE needed_buckets (
    bucket_id INTEGER PRIMARY KEY REFERENCES buckets(id)
);
"""

# The last known balance of an account; later transactions are added to it.
_BALANCE_COLUMNS = """
ALTER TABLE accounts ADD COLUMN balance_minor INTEGER;
ALTER TABLE accounts ADD COLUMN balance_date TEXT;
ALTER TABLE holdings ADD COLUMN account_id INTEGER REFERENCES accounts(id);
"""

# A part has the sign of its transaction. In reports each part counts in its own category, and
# what remains counts where the transaction is sorted; "counted" has one row for each.
_SPLIT_TABLES = """
CREATE TABLE split_parts (
    transaction_id INTEGER NOT NULL REFERENCES transactions(id),
    category_id INTEGER NOT NULL REFERENCES categories(id),
    amount_minor INTEGER NOT NULL CHECK (amount_minor != 0),
    PRIMARY KEY (transaction_id, category_id)
);
CREATE VIEW counted AS
SELECT t.id, t.account_id, t.date, t.description, k.category_id,
    coalesce(k.one_off, 0) AS one_off, 0 AS is_part,
    t.amount_minor - coalesce(
        (SELECT sum(p.amount_minor) FROM split_parts p WHERE p.transaction_id = t.id), 0
    ) AS amount_minor
FROM transactions t LEFT JOIN classifications k ON k.transaction_id = t.id
UNION ALL
SELECT t.id, t.account_id, t.date, t.description, p.category_id,
    coalesce(k.one_off, 0), 1, p.amount_minor
FROM split_parts p JOIN transactions t ON t.id = p.transaction_id
LEFT JOIN classifications k ON k.transaction_id = t.id;
"""

# The account is where the payment was last seen, or nothing if it never was.
_RECURRING_TABLES = """
CREATE TABLE recurring_payments (
    id INTEGER PRIMARY KEY,
    first_date TEXT NOT NULL,
    day INTEGER NOT NULL CHECK (day BETWEEN 1 AND 31),
    name TEXT NOT NULL,
    category_id INTEGER NOT NULL REFERENCES categories(id),
    amount_minor INTEGER NOT NULL CHECK (amount_minor > 0),
    words TEXT NOT NULL,
    account_id INTEGER REFERENCES accounts(id)
);
CREATE TABLE risk_targets (
    risk TEXT PRIMARY KEY,
    percent INTEGER NOT NULL CHECK (percent BETWEEN 1 AND 100)
);
"""

# The table earlier_totals is no longer used.
# Each entry upgrades the file by one version. Add to the end; never edit a released entry.
_MIGRATIONS = (
    _LEDGER_TABLES,
    _CLASSIFICATION_TABLES,
    _PLANNING_TABLES,
    _PERIOD_TABLES,
    _INVESTMENT_TABLES,
    _TOTALS_TABLES,
    _GROWTH_TABLES,
    _BALANCE_COLUMNS,
    _SPLIT_TABLES,
    _RECURRING_TABLES,
)


class PotwiseError(ValueError):
    """The request cannot be carried out; nothing was changed."""


def default_path() -> Path:
    """Where the ledger is kept. Set POTWISE_DB to use another file."""
    if custom := os.environ.get("POTWISE_DB"):
        return Path(custom).expanduser()
    if sys.platform == "darwin":
        folder = Path.home() / "Library/Application Support/Potwise"
    elif sys.platform == "win32":
        folder = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Potwise"
    else:
        folder = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "potwise"
    return folder / "potwise.db"


def open_database(path: Path | None = None) -> sqlite3.Connection:
    path = path or default_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.touch(mode=0o600)

    # The web server may move one request between threads, but never uses two at once.
    connection = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    if version > len(_MIGRATIONS):
        connection.close()
        raise PotwiseError(f"{path} was made by a newer version of Potwise")
    for number, tables in enumerate(_MIGRATIONS[version:], start=version + 1):
        connection.executescript(f"BEGIN; {tables} PRAGMA user_version = {number}; COMMIT;")
    return connection


@contextmanager
def atomic(connection: sqlite3.Connection) -> Iterator[None]:
    """Save everything done inside the block, or nothing if it fails. May be nested."""
    if connection.in_transaction:
        yield
        return
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        connection.execute("ROLLBACK")
        raise
    connection.execute("COMMIT")
