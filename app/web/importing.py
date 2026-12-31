"""Importing statement files in the browser.

Files that need an answer from the user, such as which account they belong to, travel
inside the form with the questions and back again. Files are never kept on disk.
"""

import sqlite3
from base64 import b64decode, b64encode
from dataclasses import dataclass, field

from fastapi import APIRouter, Request
from fastapi.responses import Response
from starlette.datastructures import FormData, UploadFile

from app.classify import apply_rules, review_queue
from app.database import PotwiseError, atomic
from app.importers import Statement, StatementError, read_statements
from app.ledger import (
    ImportResult,
    NewNumberError,
    Similar,
    SimilarTransactionsError,
    UnknownAccountError,
    account_of,
    add_account,
    import_statements,
    pair_transfers,
)
from app.reports import report_currency
from app.web.common import Database, render

router = APIRouter(prefix="/import")

_LARGEST_FILE = 50 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class Answers:
    """What the user has said about a file so far."""

    account: str = ""
    new_account: str = ""
    currency: str = ""
    similar: str = Similar.STOP.value
    new_number: bool = False


@dataclass(frozen=True, slots=True)
class Outcome:
    file_name: str
    saved: list[ImportResult] = field(default_factory=list)
    problem: str = ""
    question: str = ""
    """What to ask: "account", "number" or "similar". Empty when there is nothing to ask."""
    content: str = ""
    """The file itself in base64, when there is a question."""
    answers: Answers = Answers()


@router.get("")
def import_page(request: Request, connection: Database) -> Response:
    return _show(request, connection, [])


@router.post("")
async def import_files(request: Request, connection: Database) -> Response:
    form = await request.form(max_part_size=_LARGEST_FILE)
    given = Answers(account=_text(form, "account"))
    files = [
        (item.filename, await item.read(), given)
        for item in form.getlist("files")
        if isinstance(item, UploadFile) and item.filename
    ]
    for number in form.getlist("question"):
        content = b64decode(_text(form, f"content_{number}"))
        files.append((_text(form, f"file_name_{number}"), content, _answers(form, f"{number}")))
    if not files:
        raise PotwiseError("choose at least one file")
    outcomes = [_import(connection, *file) for file in files]
    paired = pair_transfers(connection)
    apply_rules(connection)
    return _show(request, connection, outcomes, paired)


def _answers(form: FormData, number: str) -> Answers:
    return Answers(
        account=_text(form, f"account_{number}"),
        new_account=_text(form, f"new_account_{number}"),
        currency=_text(form, f"currency_{number}"),
        similar=_text(form, f"similar_{number}") or Similar.STOP.value,
        new_number=bool(_text(form, f"new_number_{number}")),
    )


def _import(connection: sqlite3.Connection, name: str, data: bytes, answers: Answers) -> Outcome:
    statements: list[Statement] = []

    def ask(question: str, error: Exception, answers: Answers = answers) -> Outcome:
        content = b64encode(data).decode()
        return Outcome(name, [], str(error), question, content, answers)

    try:
        similar = Similar(answers.similar)
        statements = read_statements(data)
        with atomic(connection):
            account = answers.account or None
            if answers.new_account and not _is_known(connection, statements):
                account = answers.new_account
                if not _exists(connection, account):
                    add_account(connection, account, answers.currency.upper() or "GBP")
            saved = import_statements(
                connection, statements, name, account, similar, answers.new_number
            )
    except SimilarTransactionsError as error:
        return ask("similar", error)
    except NewNumberError as error:
        return ask("number", error)
    except UnknownAccountError as error:
        return ask("account", error, _guess(connection, statements))
    except (StatementError, PotwiseError) as error:
        return Outcome(name, problem=str(error))
    return Outcome(name, saved)


def _is_known(connection: sqlite3.Connection, statements: list[Statement]) -> bool:
    """Whether an earlier file, perhaps from the same upload, already named the account."""
    return all(account_of(connection, statement) is not None for statement in statements)


def _exists(connection: sqlite3.Connection, account: str) -> bool:
    found = connection.execute("SELECT 1 FROM accounts WHERE name = ?", (account,)).fetchone()
    return found is not None


def _guess(connection: sqlite3.Connection, statements: list[Statement]) -> Answers:
    """For files without an account number, suggest where the last such file went."""
    row = connection.execute(
        "SELECT a.name FROM imports i JOIN accounts a ON a.id = i.account_id "
        "WHERE i.source = ? ORDER BY i.id DESC",
        (statements[0].source,),
    ).fetchone()
    currency = statements[0].currency or report_currency(connection)
    has_number = any(statement.account_id for statement in statements)
    account = row["name"] if row and not has_number else ""
    return Answers(account=account, currency=currency)


def _show(
    request: Request, connection: sqlite3.Connection, outcomes: list[Outcome], paired: int = 0
) -> Response:
    accounts = connection.execute(
        "SELECT a.name, a.currency, count(t.id) AS count, min(t.date) AS first, "
        "max(t.date) AS last FROM accounts a LEFT JOIN transactions t ON t.account_id = a.id "
        "GROUP BY a.id ORDER BY a.id"
    ).fetchall()
    return render(
        request,
        "import.html",
        {
            "accounts": accounts,
            "outcomes": outcomes,
            "paired": paired,
            "to_sort": sum(len(group.transaction_ids) for group in review_queue(connection))
            if any(item.saved for item in outcomes)
            else 0,
        },
    )


def _text(form: FormData, name: str) -> str:
    value = form.get(name)
    return value.strip() if isinstance(value, str) else ""
