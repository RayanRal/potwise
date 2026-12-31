"""Deciding what each transaction was for.

The user's own choices win, then the first matching rule. Whatever is left waits in the
review queue, where a small local model suggests a category but never applies it.
"""

from app.classify.categories import (
    Bucket,
    Category,
    add_category,
    buckets,
    categories,
    set_target,
)
from app.classify.profile import ensure_defaults, export_profile, load_profile
from app.classify.review import (
    ReviewGroup,
    choose,
    choose_for_similar,
    review_count,
    review_queue,
    suggest_pattern,
    undo_choice,
)
from app.classify.rules import Rule, SavedRule, add_rule, apply_rules, delete_rule, rules
from app.classify.splits import Part, join_back, parts, split_off

__all__ = [
    "Bucket",
    "Category",
    "Part",
    "ReviewGroup",
    "Rule",
    "SavedRule",
    "add_category",
    "add_rule",
    "apply_rules",
    "buckets",
    "categories",
    "choose",
    "choose_for_similar",
    "delete_rule",
    "ensure_defaults",
    "export_profile",
    "join_back",
    "load_profile",
    "parts",
    "review_count",
    "review_queue",
    "rules",
    "set_target",
    "split_off",
    "suggest_pattern",
    "undo_choice",
]
