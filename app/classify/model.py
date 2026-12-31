"""Suggest categories by learning from what is already sorted. Runs entirely on this computer."""

import re
import sqlite3
from collections.abc import Sequence

from app.classify.rules import TEXT, find_rule

_ENOUGH_EXAMPLES = 100


def suggest_categories(
    connection: sqlite3.Connection, transactions: Sequence[tuple[str, int]]
) -> list[str | None]:
    """Suggest a category for each (text, amount), or None until there is enough to learn from."""
    examples = _examples(connection)
    names = [name for _, _, name in examples]
    if not transactions or len(examples) < _ENOUGH_EXAMPLES or len(set(names)) < 2:
        return [None] * len(transactions)

    # Imported here because it is slow to load and most pages do not need it.
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.pipeline import make_pipeline
    from sklearn.svm import LinearSVC

    model = make_pipeline(
        TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 5)), LinearSVC(random_state=0)
    )
    model.fit([_features(text, arriving) for text, arriving, _ in examples], names)
    found = model.predict([_features(text, amount > 0) for text, amount in transactions])
    return [str(name) for name in found]


def _examples(connection: sqlite3.Connection) -> list[tuple[str, bool, str]]:
    """What to learn from: text, whether money arrived, and the category."""
    find = find_rule(connection)
    examples = []
    for row in connection.execute(
        f"SELECT {TEXT} AS text, t.date, t.amount_minor, c.name, k.rule_id "  # noqa: S608
        "FROM transactions t JOIN classifications k ON k.transaction_id = t.id "
        "JOIN categories c ON c.id = k.category_id ORDER BY t.id"
    ).fetchall():
        name = row["name"]
        # The user's exception to a rule is about one transaction, not others like it.
        if row["rule_id"] is None and (
            saved := find(row["date"], row["amount_minor"], row["text"])
        ):
            name = saved.rule.category
        examples.append((row["text"], row["amount_minor"] > 0, name))
    # Many rows share a text, and learning each one once is just as good and much faster.
    return list(dict.fromkeys(examples))


def _features(text: str, arriving: bool) -> str:
    letters = " ".join(re.sub(r"[^\w€¥$£]|\d", " ", text.lower()).split())
    return f"{letters} {'moneyin' if arriving else 'moneyout'}"
