"""OFX 1.x bank and credit card statements."""

import html
import re

from app.importers.base import (
    Statement,
    StatementError,
    Transaction,
    clean_text,
    decode,
    parse_amount,
    parse_date,
)

# Closing tags are optional for single values in OFX 1.x, so a value ends at the next tag.
_TAG = re.compile(r"<(/?)([A-Z0-9.]+)>([^<]*)")
_STATEMENTS = {"STMTRS", "CCSTMTRS"}


class OfxImporter:
    name = "OFX"

    def matches(self, data: bytes) -> bool:
        return decode(data[:200]).lstrip().startswith("OFXHEADER:")

    def parse(self, data: bytes) -> list[Statement]:
        statements: list[Statement] = []
        fields: dict[str, str] | None = None
        transactions: list[Transaction] = []
        row: dict[str, str] | None = None

        for closing, tag, value in _TAG.findall(decode(data)):
            if tag in _STATEMENTS:
                if not closing:
                    fields, transactions = {}, []
                elif fields is not None:
                    statements.append(_statement(fields, transactions))
                    fields = None
            elif tag == "STMTTRN":
                if not closing:
                    row = {}
                elif row is not None:
                    transactions.append(_transaction(row))
                    row = None
            elif not closing:
                target = row if row is not None else fields
                if target is not None:
                    target[tag] = html.unescape(value).strip()

        if row is not None or fields is not None:
            raise StatementError("the OFX file ends in the middle of a statement")
        if not statements:
            raise StatementError("the OFX file contains no bank or card statement")
        return statements


def _statement(fields: dict[str, str], transactions: list[Transaction]) -> Statement:
    balance = fields.get("BALAMT")
    return Statement(
        source=OfxImporter.name,
        transactions=tuple(transactions),
        account_id=fields.get("ACCTID") or None,
        currency=fields.get("CURDEF") or None,
        closing_balance=parse_amount(balance) if balance else None,
    )


def _transaction(row: dict[str, str]) -> Transaction:
    missing = [tag for tag in ("DTPOSTED", "TRNAMT") if not row.get(tag)]
    if missing:
        raise StatementError(f"an OFX transaction has no {' or '.join(missing)}")
    return Transaction(
        date=parse_date(row["DTPOSTED"][:8], "%Y%m%d"),
        amount=parse_amount(row["TRNAMT"]),
        description=clean_text(row.get("NAME", "")),
        details=clean_text(row.get("MEMO", "")),
        bank_id=row.get("FITID") or None,
    )
