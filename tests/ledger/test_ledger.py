import sqlite3
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from app.cli import main
from app.database import PotwiseError, open_database
from app.importers import Statement, Transaction
from app.ledger import (
    Similar,
    SimilarTransactionsError,
    add_account,
    import_statements,
    pair,
    pair_transfers,
    paired_transfers,
    possible_transfers,
    unpair,
)


@pytest.fixture
def ledger(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    connection = open_database(tmp_path / "data" / "test.db")
    add_account(connection, "Bank")
    add_account(connection, "Card")
    yield connection
    connection.close()


def row(day: int, amount: str, text: str = "Cafe", details: str = "") -> Transaction:
    return Transaction(date(2026, 1, day), Decimal(amount), text, details)


def save(
    ledger: sqlite3.Connection,
    account: str | None,
    *rows: Transaction,
    source: str = "OFX",
    number: str | None = None,
    **options: object,
) -> tuple[int, int, int]:
    statement = Statement(source, rows, account_id=number, currency="GBP")
    [result] = import_statements(ledger, [statement], "file", account, **options)  # type: ignore[arg-type]
    return result.added, result.duplicates, result.similar_skipped


def count(ledger: sqlite3.Connection) -> int:
    return int(ledger.execute("SELECT count(*) FROM transactions").fetchone()[0])


def test_saves_exact_amounts_and_survives_reopening(tmp_path: Path) -> None:
    path = tmp_path / "test.db"
    connection = open_database(path)
    add_account(connection, "Bank")
    save(connection, "Bank", row(1, "-0.10"), row(1, "-0.20"), row(2, "1234.56"))
    connection.close()

    reopened = open_database(path)

    total = reopened.execute("SELECT sum(amount_minor) FROM transactions").fetchone()[0]
    assert total == 123426
    assert path.stat().st_mode & 0o077 == 0
    reopened.close()


def test_overlapping_files_add_only_what_is_new(ledger: sqlite3.Connection) -> None:
    assert save(ledger, "Bank", row(1, "-3.00"), row(2, "-3.00")) == (2, 0, 0)
    assert save(ledger, "Bank", row(2, "-3.00"), row(3, "-3.00")) == (1, 1, 0)


def test_identical_purchases_on_one_day_are_all_kept(ledger: sqlite3.Connection) -> None:
    assert save(ledger, "Bank", row(1, "-3.00")) == (1, 0, 0)
    assert save(ledger, "Bank", row(1, "-3.00"), row(1, "-3.00")) == (1, 1, 0)
    assert save(ledger, "Bank", row(1, "-3.00"), row(1, "-3.00")) == (0, 2, 0)


def test_the_same_row_in_another_account_is_not_a_duplicate(ledger: sqlite3.Connection) -> None:
    save(ledger, "Bank", row(1, "-3.00"))

    assert save(ledger, "Card", row(1, "-3.00")) == (1, 0, 0)


def test_formats_that_split_the_text_differently_match(ledger: sqlite3.Connection) -> None:
    save(ledger, "Bank", row(1, "-3.00", "Rent", "DD"))

    assert save(ledger, "Bank", row(1, "-3.00", "Rent DD"), source="CSV") == (0, 1, 0)


def test_formats_that_leave_out_details_match(ledger: sqlite3.Connection) -> None:
    detailed = (row(1, "-3.00", "Shop", "Offer"), row(1, "-3.00", "Shop", "Other offer"))
    save(ledger, "Card", *detailed, source="QIF")

    assert save(ledger, "Card", *[row(1, "-3.00", "Shop")] * 3, source="CSV") == (1, 2, 0)


def test_different_details_in_one_format_are_different_rows(ledger: sqlite3.Connection) -> None:
    save(ledger, "Bank", row(1, "-3.00", "Transfer", "Rent"))

    assert save(ledger, "Bank", row(1, "-3.00", "Transfer", "Food")) == (1, 0, 0)


def test_other_dates_in_another_format_need_a_decision(ledger: sqlite3.Connection) -> None:
    save(ledger, "Card", row(1, "-3.00"), row(10, "-8.00"))
    again = (row(2, "-3.00"), row(20, "-8.00"))

    with pytest.raises(SimilarTransactionsError, match="1 transactions"):
        save(ledger, "Card", *again, source="CSV")
    assert count(ledger) == 2

    assert save(ledger, "Card", *again, source="CSV", similar=Similar.SKIP) == (1, 0, 1)
    assert count(ledger) == 3


def test_repeat_purchases_in_one_format_are_not_questioned(ledger: sqlite3.Connection) -> None:
    save(ledger, "Card", row(1, "-3.00"))

    assert save(ledger, "Card", row(2, "-3.00")) == (1, 0, 0)


def test_remembers_which_account_a_number_belongs_to(ledger: sqlite3.Connection) -> None:
    with pytest.raises(PotwiseError, match="name the account"):
        save(ledger, None, row(1, "-1.00"), number="1111")
    save(ledger, "Bank", row(1, "-1.00"), number="1111")

    assert save(ledger, None, row(2, "-1.00"), number="1111") == (1, 0, 0)
    with pytest.raises(PotwiseError, match="belongs to Bank"):
        save(ledger, "Card", row(3, "-1.00"), number="1111")
    with pytest.raises(PotwiseError, match="different account number"):
        save(ledger, "Bank", row(3, "-1.00"), number="2222")
    assert save(ledger, "Bank", row(3, "-1.00"), number="2222", new_number=True) == (1, 0, 0)
    assert "1111" not in "".join(ledger.iterdump())


def test_a_failing_file_saves_nothing(ledger: sqlite3.Connection) -> None:
    good = Statement("OFX", (row(1, "-1.00"),), currency="GBP")
    bad = Statement("OFX", (row(1, "-1.00"),), currency="EUR")

    with pytest.raises(PotwiseError, match="EUR"):
        import_statements(ledger, [good, bad], "file", "Bank")

    assert count(ledger) == 0


def test_pairs_each_transfer_once(ledger: sqlite3.Connection) -> None:
    save(ledger, "Bank", row(1, "-50.00", "Card bill"), row(1, "-50.00", "Card bill"))
    save(ledger, "Card", row(1, "50.00", "PAYMENT RECEIVED"), row(3, "50.00", "PAYMENT RECEIVED"))

    assert pair_transfers(ledger) == 2
    assert pair_transfers(ledger) == 0
    assert len({t.in_id for t in paired_transfers(ledger)}) == 2


def test_does_not_pair_a_refund_with_a_purchase(ledger: sqlite3.Connection) -> None:
    save(ledger, "Bank", row(1, "-20.00", "Bookshop"))
    save(ledger, "Card", row(1, "20.00", "Shoe shop refund"))

    assert pair_transfers(ledger) == 0
    [possible] = possible_transfers(ledger)
    pair(ledger, possible.out_id, possible.in_id)
    assert possible_transfers(ledger) == []


@pytest.mark.parametrize(
    ("account", "day", "amount"),
    [("Bank", 1, "50.00"), ("Card", 9, "50.00"), ("Card", 1, "50.01")],
    ids=["same account", "too late", "other amount"],
)
def test_does_not_pair_what_does_not_fit(
    ledger: sqlite3.Connection, account: str, day: int, amount: str
) -> None:
    save(ledger, "Bank", row(1, "-50.00", "Card bill"))
    save(ledger, account, row(day, amount, "PAYMENT RECEIVED"))

    assert pair_transfers(ledger) == 0


def test_an_undone_pair_stays_undone(ledger: sqlite3.Connection) -> None:
    save(ledger, "Bank", row(1, "-50.00", "Gift"))
    save(ledger, "Card", row(1, "50.00", "Payment from a friend"))
    pair_transfers(ledger)
    [wrong] = paired_transfers(ledger)

    unpair(ledger, wrong.out_id, wrong.in_id)

    assert pair_transfers(ledger) == 0
    assert paired_transfers(ledger) == []


def test_manual_pairs_must_balance(ledger: sqlite3.Connection) -> None:
    save(ledger, "Bank", row(1, "-50.00"))
    save(ledger, "Card", row(1, "40.00"))

    with pytest.raises(PotwiseError, match="same amount"):
        pair(ledger, 1, 2)


def test_command_line_import(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("POTWISE_DB", str(tmp_path / "cli.db"))
    statement = tmp_path / "card.txt"
    statement.write_text("Date,Description,Amount\n27/01/2026,Cafe,4.84\n")

    assert main(["import", str(statement), "--account", "Card"]) == 1
    assert main(["add-account", "Card"]) == 0
    assert main(["import", str(statement), "--account", "Card"]) == 0
    assert "1 added, 0 already there" in capsys.readouterr().out
