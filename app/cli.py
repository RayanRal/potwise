"""The potwise command."""

import argparse
import sqlite3
import sys
from pathlib import Path

import uvicorn

from app.classify import apply_rules, ensure_defaults, export_profile, load_profile
from app.database import PotwiseError, default_path, open_database
from app.importers import StatementError, read_statements
from app.ledger import (
    Similar,
    SimilarTransactionsError,
    Transfer,
    add_account,
    import_statements,
    pair,
    pair_transfers,
    paired_transfers,
    possible_transfers,
    unpair,
)


def main(arguments: list[str] | None = None) -> int:
    options = _parser().parse_args(arguments)
    if options.command == "serve":
        uvicorn.run("app.main:app", host="127.0.0.1", port=options.port)
        return 0
    try:
        connection = open_database()
        ensure_defaults(connection)
    except (PotwiseError, OSError, sqlite3.Error) as error:
        print(f"cannot open the database: {error}", file=sys.stderr)
        return 1
    try:
        if options.command == "import":
            return _import(connection, options)
        if options.command == "add-account":
            add_account(connection, options.name, options.currency)
        elif options.command == "pair":
            pair(connection, options.out_id, options.in_id)
            apply_rules(connection)
        elif options.command == "unpair":
            unpair(connection, options.out_id, options.in_id)
            apply_rules(connection)
        elif options.command == "load-profile":
            missing = load_profile(connection, options.file.read_text(encoding="utf-8"))
            print("Profile loaded")
            if missing:
                print(f"{missing} corrections match no imported transaction and were left out")
        elif options.command == "export-profile":
            print(export_profile(connection, options.with_corrections), end="")
        elif options.command == "transfers":
            _print_transfers("Paired", paired_transfers(connection))
            _print_transfers("Possible, not paired", possible_transfers(connection))
        else:
            _status(connection)
    except (PotwiseError, OSError, UnicodeDecodeError) as error:
        print(error, file=sys.stderr)
        return 1
    finally:
        connection.close()
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="potwise")
    commands = parser.add_subparsers(dest="command", required=True)

    serve = commands.add_parser("serve", help="open the web app on this computer only")
    serve.add_argument("--port", type=int, default=8000)

    commands.add_parser("status", help="show accounts and what they hold")
    commands.add_parser("transfers", help="list transfers between your accounts")

    account = commands.add_parser("add-account", help="add one of your accounts")
    account.add_argument("name")
    account.add_argument("--currency", default="GBP")

    importing = commands.add_parser("import", help="save statement files")
    importing.add_argument("files", nargs="+", type=Path)
    importing.add_argument("--account", help="needed the first time, and for files with no number")
    importing.add_argument(
        "--similar",
        choices=[Similar.SKIP.value, Similar.KEEP.value],
        default=Similar.STOP.value,
        help="skip or keep rows that another format already gave with a slightly different date",
    )
    importing.add_argument(
        "--new-number", action="store_true", help="the account has a new number, e.g. a new card"
    )

    load = commands.add_parser("load-profile", help="add categories and rules from a file")
    load.add_argument("file", type=Path)

    export = commands.add_parser("export-profile", help="print your categories and rules")
    export.add_argument(
        "--with-corrections",
        action="store_true",
        help="include choices for single transactions; for a private backup, not for sharing",
    )

    for name, text in (("pair", "mark two rows as a transfer"), ("unpair", "undo a pair")):
        command = commands.add_parser(name, help=text)
        command.add_argument("out_id", type=int)
        command.add_argument("in_id", type=int)
    return parser


def _import(connection: sqlite3.Connection, options: argparse.Namespace) -> int:
    failed = False
    for path in options.files:
        try:
            results = import_statements(
                connection,
                read_statements(path.read_bytes()),
                path.name,
                options.account,
                Similar(options.similar),
                options.new_number,
            )
        except SimilarTransactionsError as error:
            print(
                f"{path.name}: not imported. {error}. Use --similar skip if they are the same "
                "purchases, or --similar keep if they are not.",
                file=sys.stderr,
            )
            failed = True
        except (OSError, StatementError, PotwiseError) as error:
            print(f"{path.name}: not imported. {error}", file=sys.stderr)
            failed = True
        else:
            for result in results:
                print(
                    f"{path.name}: {result.account}, {result.added} added, "
                    f"{result.duplicates} already there, {result.similar_skipped} similar skipped"
                )
    print(f"{pair_transfers(connection)} new transfers paired")
    apply_rules(connection)
    return int(failed)


def _status(connection: sqlite3.Connection) -> None:
    print(f"Database: {default_path()}")
    for row in connection.execute(
        "SELECT a.name, count(t.id) AS rows, min(t.date) AS first, max(t.date) AS last "
        "FROM accounts a LEFT JOIN transactions t ON t.account_id = a.id "
        "GROUP BY a.id ORDER BY a.id"
    ):
        period = f", {row['first']} to {row['last']}" if row["rows"] else ""
        print(f"{row['name']}: {row['rows']} transactions{period}")
    print(f"Transfers paired: {len(paired_transfers(connection))}")


def _print_transfers(title: str, transfers: list[Transfer]) -> None:
    print(f"{title}: {len(transfers)}")
    for item in transfers:
        print(
            f"  {item.out_id} -> {item.in_id}  {item.out_date}  "
            f"{item.amount_minor / 100:,.2f} {item.currency}  "
            f"{item.out_account} ({item.out_description}) -> "
            f"{item.in_account} ({item.in_description})"
        )


if __name__ == "__main__":
    sys.exit(main())
