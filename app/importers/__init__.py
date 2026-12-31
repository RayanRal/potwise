"""Turn bank files into standard transactions.

To support another format, write an Importer and add it to IMPORTERS.
"""

from app.importers.base import (
    Importer,
    Statement,
    StatementError,
    Transaction,
    UnsupportedFileError,
)
from app.importers.csv_file import AMEX_CSV, HSBC_CSV
from app.importers.hsbc_card_pdf import HsbcCardPdfImporter
from app.importers.ofx import OfxImporter
from app.importers.qif import QifImporter
from app.importers.revolut_pdf import RevolutPdfImporter

IMPORTERS: tuple[Importer, ...] = (
    OfxImporter(),
    QifImporter(),
    AMEX_CSV,
    HSBC_CSV,
    RevolutPdfImporter(),
    HsbcCardPdfImporter(),
)


def read_statements(data: bytes) -> list[Statement]:
    for importer in IMPORTERS:
        if importer.matches(data):
            return importer.parse(data)
    raise UnsupportedFileError("this file is not in a supported format")


__all__ = [
    "IMPORTERS",
    "Importer",
    "Statement",
    "StatementError",
    "Transaction",
    "UnsupportedFileError",
    "read_statements",
]
