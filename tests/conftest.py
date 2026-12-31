import sqlite3
from collections.abc import Callable, Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from app.classify import apply_rules, ensure_defaults
from app.database import open_database
from app.importers import Statement, Transaction
from app.ledger import add_account, import_statements, pair_transfers

Save = Callable[..., None]


@pytest.fixture
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[sqlite3.Connection]:
    """A new database with the default categories and two accounts."""
    path = tmp_path / "potwise.db"
    monkeypatch.setenv("POTWISE_DB", str(path))
    connection = open_database()
    ensure_defaults(connection)
    add_account(connection, "Bank")
    add_account(connection, "Card")
    yield connection
    connection.close()


@pytest.fixture
def save(database: sqlite3.Connection) -> Save:
    def save(*rows: tuple[str, str, str], account: str = "Bank") -> None:
        """Import rows of (date, amount, description), then pair and sort as the app does."""
        transactions = tuple(
            Transaction(date.fromisoformat(day), Decimal(amount), text)
            for day, amount, text in rows
        )
        import_statements(database, [Statement("Test", transactions)], "file", account)
        pair_transfers(database)
        apply_rules(database)

    return save
