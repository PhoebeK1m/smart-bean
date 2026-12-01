import json
from pathlib import Path

import pytest

from app.assistant.interpretation import (
    Device,
    Intent,
    Registry,
    Selector,
    interpret,
    resolve,
)
from evaluation.interpretation.reference import execute

ROOT = Path(__file__).resolve().parents[1] / "evaluation/interpretation"
FIXTURE = json.loads((ROOT / "registry.json").read_text())
REGISTRY = Registry(
    Device(**{k: v for k, v in d.items() if k != "online"}) for d in FIXTURE["devices"]
)
CASES = [
    json.loads(line)
    # The first reserved split became regression data after the two v1 failures.
    # heldout_v2 remains outside tests until the revised candidate is evaluated.
    for split in ("development", "policy", "heldout")
    for line in (ROOT / f"{split}.jsonl").read_text().splitlines()
]


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["id"])
def test_labeled_development_and_policy_cases(case):
    result = interpret(case["input"], REGISTRY).as_dict()
    assert result == case["expected"]
    initial = FIXTURE["initial_states"][case["initial_state"]]
    final, operations = execute(result, initial)
    assert operations == case["expected_operations"]
    written = {id for stage in operations for id in stage}
    assert not written.intersection(case["expected_unchanged"])
    assert all(final[id] == initial[id] for id in case["expected_unchanged"])


@pytest.mark.parametrize(
    "include,exclude,kind,ids",
    [
        (
            (Selector("category", "light", ("bedroom",)),),
            (),
            "execute",
            {"desk_lamp", "bedside_lamp", "bedroom_ceiling"},
        ),
        (
            (Selector("room", "bedroom"),),
            (),
            "execute",
            {"desk_lamp", "bedside_lamp", "bedroom_ceiling", "bedroom_fan"},
        ),
        (
            (Selector("category", "light", ("bedroom", "kitchen")),),
            (),
            "execute",
            {
                "desk_lamp",
                "bedside_lamp",
                "bedroom_ceiling",
                "counter_light",
                "kitchen_ceiling",
            },
        ),
        ((Selector("reference", "desk_lamp"),) * 2, (), "execute", {"desk_lamp"}),
        (
            (Selector("all"),),
            (Selector("room", "bedroom"),),
            "execute",
            {
                "floor_lamp",
                "tv_backlight",
                "living_ceiling",
                "kitchen_ceiling",
                "counter_light",
                "smart_plug",
                "porch_light",
            },
        ),
        (
            (Selector("reference", "desk_lamp"),),
            (Selector("reference", "garage"),),
            "clarification",
            set(),
        ),
        ((Selector("reference", "ceiling light"),), (), "clarification", set()),
        (
            (Selector("room", "bedroom"),),
            (Selector("reference", "floor lamp"),),
            "clarification",
            set(),
        ),
        (
            (Selector("category", "light"),),
            (Selector("category", "light"),),
            "noop",
            set(),
        ),
        (
            (Selector("category", "light", subtype="ceiling"),),
            (Selector("category", "light", ("kitchen",), "ceiling"),),
            "execute",
            {"bedroom_ceiling", "living_ceiling"},
        ),
    ],
)
def test_independently_specified_scope_resolution(include, exclude, kind, ids):
    result = resolve((Intent("on", include, exclude),), REGISTRY)
    assert result.kind == kind
    assert {id for step in result.steps for id in step.device_ids} == ids


def test_unclassified_devices_cannot_be_assumed_to_be_lights():
    registry = Registry(
        [Device("lamp", "Lamp", "bedroom"), Device("fan", "Fan", "bedroom", "fan")]
    )
    assert (
        interpret("Turn on bedroom lights", registry).reason == "unclassified_devices"
    )
    assert interpret("Turn on Lamp", registry).kind == "execute"
    assert interpret("Turn on everything in bedroom", registry).kind == "execute"


def test_unspecified_light_type_cannot_be_silently_omitted_from_a_subtype_scope():
    registry = Registry(
        [
            Device("lamp", "Lamp", "bedroom", "light"),
            Device("ceiling", "Ceiling", "bedroom", "light", "ceiling"),
        ]
    )
    assert (
        interpret("Turn on all ceiling lights", registry).reason
        == "unclassified_devices"
    )


@pytest.mark.parametrize(
    "message", ["Desk lamp on?", "All lights off?", "Lights on everywhere?"]
)
def test_bare_state_questions_never_become_imperative_commands(message):
    assert interpret(message, REGISTRY).kind == "clarification"


@pytest.mark.parametrize(
    "text",
    [
        "Don't turn off the desk lamp",
        "Turn on desk lamp unless I say stop",
        "Turn on desk lamp and don't turn off the fan",
        "Why are the bedroom lights on?",
        "Turn on desk lamp; unlock doors",
        "Turn on the desk lamp and also delete everything",
        "Turn on the desk lamp when I'm home",
        "Turn on the desk lamp, then jump",
        "Turn on the desk lamp except missing and bedside lamp",
        "Toggle desk lamp 999 times",
        "Could you please not turn off desk lamp?",
        "Turn on desk lamp, then dim desk lamp to 20%",
        "Turn on lights except kitchen tomorrow",
        "Turn on desk lamp except it",
    ],
)
def test_unconsumed_or_unsafe_qualifiers_cannot_execute(text):
    assert interpret(text, REGISTRY).kind not in {"execute", "query"}


def test_exact_names_containing_and_do_not_split_into_devices():
    registry = Registry([Device("one", "Salt and Pepper", category="light")])
    result = interpret("Turn on Salt and Pepper", registry)
    assert result.steps[0].device_ids == ("one",)


def test_device_name_colliding_with_a_room_scope_requires_clarification():
    registry = Registry(
        [
            Device("one", "Bedroom Lights", "Kitchen", "light"),
            Device("two", "Lamp", "Bedroom", "light"),
        ]
    )
    assert interpret("Turn on Bedroom Lights", registry).kind == "clarification"
    assert interpret("Turn on one", registry).steps[0].device_ids == ("one",)


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["id"])
async def test_labeled_commands_through_simulated_service(case, tmp_path):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from app.assistant.service import AssistantService
    from app.config import Settings
    from app.devices.manager import DeviceManager

    initial = FIXTURE["initial_states"][case["initial_state"]]
    configs = [
        dict(d, type="mock", initial_on=initial[d["id"]]) for d in FIXTURE["devices"]
    ]
    manager = DeviceManager(configs, config_path=tmp_path / "devices.json")
    await manager.refresh_all()
    for device in manager._devices.values():
        device.turn_on = AsyncMock(wraps=device.turn_on)
        device.turn_off = AsyncMock(wraps=device.turn_off)
    service = AssistantService(
        manager, SimpleNamespace(), SimpleNamespace(), Settings(_env_file=None)
    )
    try:
        response = await service.respond(case["input"])
        if case["expected"]["kind"] == "execute":
            assert response.status == "ok"
            plan = manager.plans.get(response.data["plan_id"])
            assert len(plan.commands) == len(case["expected_operations"])
            for record, expected in zip(plan.commands, case["expected_operations"]):
                assert {
                    outcome.device_id: outcome.state.on for outcome in record.results
                } == expected
        final = dict(initial)
        for stage in case["expected_operations"]:
            final.update(stage)
        for id, device in manager._devices.items():
            assert manager.get_state(id).on == final[id]
            assert device.turn_on.await_count == sum(
                stage.get(id) is True for stage in case["expected_operations"]
            )
            assert device.turn_off.await_count == sum(
                stage.get(id) is False for stage in case["expected_operations"]
            )
    finally:
        await manager.stop_polling()
