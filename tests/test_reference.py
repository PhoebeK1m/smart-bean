import pytest

from evaluation.reference import PowerCommand, Reference
from evaluation.run import compare


def test_reference_hand_calculated_mixed_room_and_group():
    reference = Reference(
        {"a": True, "b": False, "c": False}, {"a": "room", "b": "room", "c": "other"}
    )
    assert reference.apply(PowerCommand("toggle", room="room")) == {
        "a": True,
        "b": True,
    }
    assert reference.apply(PowerCommand("toggle", room="room")) == {
        "a": False,
        "b": False,
    }
    assert reference.apply(PowerCommand("on", ("b", "c"))) == {"b": True, "c": True}
    assert reference.apply(PowerCommand("toggle", ("a", "b"))) == {
        "a": True,
        "b": False,
    }
    assert reference.apply(PowerCommand("off", ("c",))) == {"c": False}
    assert reference.states == {"a": True, "b": False, "c": False}
    assert reference.writes == {
        "a": [True, False, True],
        "b": [True, False, True, False],
        "c": [True, False],
    }


@pytest.mark.parametrize("seed", [0, 1, 17, 20261130])
async def test_overlapping_workloads_match_independent_reference(seed):
    assert await compare(seed) >= 100
