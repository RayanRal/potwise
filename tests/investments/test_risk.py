import sqlite3

import pytest

from app.database import PotwiseError
from app.investments import risk_split, risk_targets, set_risk_targets


def test_says_what_to_move_to_reach_the_target() -> None:
    split = risk_split({"Low": 60000, "High": 40000}, {"High": 60, "Low": 40})

    assert split is not None
    assert [(share.risk, share.percent, share.target) for share in split.shares] == [
        ("High", 40, 60),
        ("Low", 60, 40),
    ]
    (move,) = split.moves
    assert (move.amount, move.source, move.destination) == (20000, "Low", "High")


def test_moves_from_several_risks_add_up() -> None:
    split = risk_split({"Low": 50000, "Medium": 50000}, {"High": 70, "Low": 20, "Medium": 10})

    assert split is not None
    assert sum(move.amount for move in split.moves) == 70000
    assert {move.destination for move in split.moves} == {"High"}


def test_small_drift_is_left_alone() -> None:
    split = risk_split({"Low": 44000, "High": 56000}, {"High": 60, "Low": 40})

    assert split is not None and split.moves == ()


@pytest.mark.parametrize(
    ("amounts", "targets"), [({}, {"High": 100}), ({"Low": 1}, {}), ({"Low": -1}, {"Low": 100})]
)
def test_nothing_to_compare(amounts: dict[str, int], targets: dict[str, int]) -> None:
    assert risk_split(amounts, targets) is None


def test_targets_are_saved_only_when_they_make_sense(database: sqlite3.Connection) -> None:
    set_risk_targets(database, {"High": 60, "Low": 40, "Medium": 0})
    for wrong in ({"High": 60}, {"High": 160, "Low": -60}, {"Huge": 100}):
        with pytest.raises(PotwiseError):
            set_risk_targets(database, wrong)
    assert risk_targets(database) == {"High": 60, "Low": 40}

    set_risk_targets(database, {})
    assert risk_targets(database) == {}
