"""QIF credit card exports with day-first dates, as produced by Amex UK."""

from app.importers.base import (
    Statement,
    StatementError,
    Transaction,
    clean_text,
    decode,
    parse_amount,
    parse_date,
)

_HEADER = "!Type:CCard"
_KNOWN_FIELDS = set("DTPMN")


class QifImporter:
    name = "QIF"

    def matches(self, data: bytes) -> bool:
        return decode(data[:200]).lstrip().startswith(_HEADER)

    def parse(self, data: bytes) -> list[Statement]:
        transactions: list[Transaction] = []
        row: dict[str, str] = {}

        for number, line in enumerate(decode(data).splitlines(), start=1):
            if not line.strip() or line.strip() == _HEADER:
                continue
            field, value = line[0], line[1:]
            try:
                if field == "^":
                    transactions.append(_transaction(row))
                    row = {}
                elif field in _KNOWN_FIELDS and field not in row:
                    row[field] = value
                else:
                    raise StatementError(f"unexpected field {field!r}")
            except StatementError as error:
                raise StatementError(f"line {number}: {error}") from error

        if row:
            raise StatementError("the QIF file ends in the middle of a transaction")
        return [Statement(source=self.name, transactions=tuple(transactions))]


def _transaction(row: dict[str, str]) -> Transaction:
    if "D" not in row or "T" not in row:
        raise StatementError("a transaction has no date or no amount")
    return Transaction(
        date=parse_date(row["D"], "%d/%m/%Y"),
        amount=parse_amount(row["T"]),
        description=clean_text(row.get("P", "")),
        details=clean_text(row.get("M", "")),
    )
