"""Check files without saving anything: python -m app.importers FILE..."""

import sys
from decimal import Decimal
from pathlib import Path

from app.importers import StatementError, read_statements


def main(paths: list[str]) -> int:
    if not paths:
        print("usage: python -m app.importers FILE...", file=sys.stderr)
        return 2
    failed = False
    for path in map(Path, paths):
        try:
            statements = read_statements(path.read_bytes())
        except (OSError, StatementError) as error:
            print(f"{path.name}: {error}", file=sys.stderr)
            failed = True
            continue
        for statement in statements:
            rows = statement.transactions
            dates = [row.date for row in rows]
            period = f"{min(dates)} to {max(dates)}" if dates else "no transactions"
            money_in = sum((row.amount for row in rows if row.amount > 0), Decimal(0))
            money_out = -sum((row.amount for row in rows if row.amount < 0), Decimal(0))
            print(
                f"{path.name}: {statement.source}, {len(rows)} transactions, {period}, "
                f"in {money_in:,.2f}, out {money_out:,.2f}"
            )
    return int(failed)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
