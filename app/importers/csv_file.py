"""CSV exports. Supporting another bank's CSV means adding one CsvImporter."""

import csv
import io
from dataclasses import dataclass

from app.importers.base import (
    Statement,
    StatementError,
    Transaction,
    clean_text,
    decode,
    parse_amount,
    parse_date,
)


@dataclass(frozen=True, slots=True)
class CsvImporter:
    name: str
    header: tuple[str, ...] | None
    """The exact header row, or None when the file starts with a transaction."""
    columns: int = 3
    date_column: int = 0
    description_column: int = 1
    amount_column: int = 2
    date_format: str = "%d/%m/%Y"
    spending_is_positive: bool = False

    def matches(self, data: bytes) -> bool:
        try:
            first = next(csv.reader(io.StringIO(decode(data))), None)
            if first is None:
                return False
            if self.header is not None:
                return tuple(first) == self.header
            self._transaction(first)
        except (StatementError, csv.Error):
            return False
        return True

    def parse(self, data: bytes) -> list[Statement]:
        reader = csv.reader(io.StringIO(decode(data)))
        if self.header is not None:
            next(reader, None)
        transactions = []
        try:
            for row in reader:
                if row:
                    transactions.append(self._transaction(row))
        except (StatementError, csv.Error) as error:
            raise StatementError(f"line {reader.line_num}: {error}") from error
        return [Statement(source=self.name, transactions=tuple(transactions))]

    def _transaction(self, row: list[str]) -> Transaction:
        if len(row) != self.columns:
            raise StatementError(f"expected {self.columns} columns, found {len(row)}")
        amount = parse_amount(row[self.amount_column])
        return Transaction(
            date=parse_date(row[self.date_column], self.date_format),
            amount=-amount if self.spending_is_positive else amount,
            description=clean_text(row[self.description_column]),
        )


AMEX_CSV = CsvImporter(
    name="Amex CSV",
    header=("Date", "Description", "Amount"),
    spending_is_positive=True,
)
HSBC_CSV = CsvImporter(name="HSBC CSV", header=None)
