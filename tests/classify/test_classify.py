import sqlite3
from datetime import date

import pytest

from app.classify import (
    Category,
    Rule,
    add_category,
    add_rule,
    apply_rules,
    choose,
    choose_for_similar,
    delete_rule,
    ensure_defaults,
    export_profile,
    load_profile,
    review_queue,
    rules,
    suggest_pattern,
    undo_choice,
)
from app.database import PotwiseError
from tests.conftest import Save


def sorted_as(database: sqlite3.Connection) -> list[str | None]:
    return [
        row[0]
        for row in database.execute(
            "SELECT c.name FROM transactions t LEFT JOIN classifications k "
            "ON k.transaction_id = t.id LEFT JOIN categories c ON c.id = k.category_id "
            "ORDER BY t.id"
        )
    ]


def test_defaults_match_whole_words_only(database: sqlite3.Connection, save: Save) -> None:
    save(
        ("2026-01-01", "-5.00", "NETFLIX.COM"),
        ("2026-01-01", "-2.90", "TFL TRAVEL CH"),
        ("2026-01-02", "-30.00", "TESCO STORES 1234"),
        ("2026-01-03", "-9.00", "Corner Shop"),
    )

    assert sorted_as(database) == ["Subscriptions", "Transport", "Groceries", None]


def test_newer_rules_win_and_deleting_one_restores_the_old(
    database: sqlite3.Connection, save: Save
) -> None:
    save(("2026-01-02", "-30.00", "TESCO CAFE"))

    add_rule(database, Rule("tesco  cafe", "Eating out"))
    assert sorted_as(database) == ["Eating out"]

    delete_rule(database, rules(database)[0].id)
    assert sorted_as(database) == ["Groceries"]


def test_rules_can_depend_on_direction_and_dates(database: sqlite3.Connection, save: Save) -> None:
    save(
        ("2026-01-01", "-50.00", "ACME"),
        ("2026-01-01", "50.00", "ACME"),
        ("2026-02-01", "-50.00", "ACME"),
    )

    add_rule(
        database,
        Rule("ACME", "Travel", direction="out", date_from=date(2026, 2, 1), date_to=None),
    )

    assert sorted_as(database) == [None, None, "Travel"]


def test_the_users_choice_survives_rule_changes(database: sqlite3.Connection, save: Save) -> None:
    save(("2026-01-02", "-30.00", "TESCO"), ("2026-01-03", "-30.00", "TESCO"))

    choose(database, [1], "Gifts", one_off=True)
    add_rule(database, Rule("TESCO", "Shopping"))
    assert sorted_as(database) == ["Gifts", "Shopping"]

    undo_choice(database, 1)
    assert sorted_as(database) == ["Shopping", "Shopping"]


def test_choosing_for_similar_sorts_past_and_future_rows(
    database: sqlite3.Connection, save: Save
) -> None:
    save(("2026-01-02", "-30.00", "SQ *BOARD BARN 12"), ("2026-01-03", "-10.00", "Board Barn"))
    [first, second] = review_queue(database)

    choose_for_similar(database, first.transaction_ids, Rule(first.pattern, "Shopping"))
    save(("2026-01-04", "-1.00", "BOARD BARN LONDON"))

    assert second.pattern == "Board Barn"
    assert sorted_as(database) == ["Shopping", "Shopping", "Shopping"]


def test_a_rule_must_match_what_it_was_made_from(database: sqlite3.Connection, save: Save) -> None:
    save(("2026-01-02", "-30.00", "Board Barn"))

    with pytest.raises(PotwiseError, match="does not match"):
        choose_for_similar(database, [1], Rule("Bored Barn", "Shopping"))
    with pytest.raises(PotwiseError, match="not a valid pattern"):
        add_rule(database, Rule("(", "Shopping", is_regex=True))

    assert sorted_as(database) == [None]


def test_transfers_are_not_sorted_or_reviewed(database: sqlite3.Connection, save: Save) -> None:
    save(("2026-01-01", "-50.00", "Card bill"))
    save(("2026-01-01", "50.00", "Payment received"), account="Card")

    assert review_queue(database) == []
    with pytest.raises(PotwiseError, match="unpair it first"):
        choose(database, [1], "Shopping", one_off=False)


def test_suggests_from_what_is_sorted_but_never_applies_it(
    database: sqlite3.Connection, save: Save
) -> None:
    add_rule(database, Rule("Grocer", "Groceries"))
    add_rule(database, Rule("Cinema", "Events, games & culture"))
    names = [chr(97 + number // 26) + chr(97 + number % 26) for number in range(60)]
    save(*[("2026-01-01", "-1.00", f"{name} Grocer") for name in names])
    assert suggestion_for("Village Grocers", database, save) is None

    save(*[("2026-01-02", "-1.00", f"{name} Cinema") for name in names])

    assert {group.description: group.suggestion for group in review_queue(database)} == {
        "Village Grocers": "Groceries"
    }
    assert sorted_as(database).count(None) == 1

    # Exceptions to a rule are not learned.
    choose(database, list(range(1, 61)), "Gifts", one_off=False)
    assert [group.suggestion for group in review_queue(database)] == ["Groceries"]


def suggestion_for(text: str, database: sqlite3.Connection, save: Save) -> str | None:
    save(("2026-01-03", "-1.00", text))
    return {group.description: group.suggestion for group in review_queue(database)}[text]


@pytest.mark.parametrize(
    ("description", "pattern"),
    [
        ("SQ *OAK CAFE LONDON GBR", "OAK CAFE LONDON"),
        ("SumUp *Pie Stall", "Pie Stall"),
        ("BIG SHOP 2283 2283TE LEEDS", "BIG SHOP"),
        ("7-Eleven", "7-Eleven"),
        ("SPORTS CLUB", "SPORTS CLUB"),
        ("SQ", "SQ"),
    ],
)
def test_suggested_words_match_their_description(description: str, pattern: str) -> None:
    assert suggest_pattern(description) == pattern
    assert Rule(pattern, "Shopping").compiled().search(description)


def test_a_profile_can_be_exported_and_loaded_again(
    database: sqlite3.Connection, save: Save
) -> None:
    save(("2026-01-01", "-9.50", "Corner Shop"), ("2026-01-01", "-9.50", "Corner Shop"))
    add_category(database, Category("Pets", "Essentials"))
    add_rule(database, Rule("Vet", "Pets", one_off=True, direction="out"))
    add_rule(database, Rule(r"kennel|cattery", "Pets", is_regex=True, date_to=date(2026, 5, 1)))
    choose(database, [1, 2], "Pets", one_off=True)
    before = [saved.rule for saved in rules(database)]

    private = export_profile(database, include_corrections=True)
    assert "Corner Shop" not in export_profile(database)
    database.execute("DELETE FROM classifications")

    assert load_profile(database, private) == 0
    assert [saved.rule for saved in rules(database)] == before
    assert sorted_as(database) == ["Pets", "Pets"]
    assert export_profile(database, include_corrections=True) == private


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("nonsense", "not valid TOML"),
        ("[[rule]]\n", "unknown section"),
        ('[[rules]]\ncategory = "Rent"\nword = ["x"]\n', "unknown field"),
        ('[[rules]]\ncategory = "Rent"\n', "either words or regex"),
        ('[[rules]]\ncategory = "Nope"\nwords = ["x"]\n', "no category called"),
        ('[[categories]]\nname = "Pets"\n', "has no 'bucket'"),
    ],
)
def test_a_bad_profile_changes_nothing(
    database: sqlite3.Connection, text: str, message: str
) -> None:
    before = export_profile(database)

    with pytest.raises(PotwiseError, match=message):
        load_profile(database, '[[categories]]\nname = "New"\nbucket = "Leisure"\n' + text)

    assert export_profile(database) == before


def test_defaults_are_loaded_only_once(database: sqlite3.Connection) -> None:
    delete_rule(database, rules(database)[0].id)
    before = export_profile(database)

    ensure_defaults(database)
    apply_rules(database)

    assert export_profile(database) == before
