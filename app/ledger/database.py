"""The SQLite file holding the ledger. It lives outside the repo."""

import os
import sqlite3
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

SCHEMA_VERSION = 1

# Amounts are whole minor units (pence), so sums are exact.
_SCHEMA = f"""
BEGIN;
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
PRAGMA user_version = {SCHEMA_VERSION};
COMMIT;
"""


class LedgerError(ValueError):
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


def open_ledger(path: Path | None = None) -> sqlite3.Connection:
    path = path or default_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.touch(mode=0o600)

    connection = sqlite3.connect(path, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    if version == 0:
        connection.executescript(_SCHEMA)
    elif version != SCHEMA_VERSION:
        connection.close()
        raise LedgerError(f"{path} was made by a different version of Potwise")
    return connection


@contextmanager
def atomic(connection: sqlite3.Connection) -> Iterator[None]:
    """Save everything done inside the block, or nothing if it fails."""
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        connection.execute("ROLLBACK")
        raise
    connection.execute("COMMIT")
