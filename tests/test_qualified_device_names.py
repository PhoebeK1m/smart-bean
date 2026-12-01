import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.assistant.interpretation import Device, Registry, interpret
from app.assistant.service import AssistantService
from app.config import Settings
from app.devices.manager import DeviceManager

DEMO_LIGHTS_EXCEPT_PORCH = (
    "bedroom_ceiling",
    "bedside",
    "desk",
    "kitchen_ceiling",
    "living_ceiling",
)


@pytest.fixture
def demo_config():
    path = Path(__file__).resolve().parents[1] / "config/devices.demo.json"
    return json.loads(path.read_text())


@pytest.fixture
def demo_registry(demo_config):
    return Registry(
        Device(d["id"], d["name"], d["room"], d["category"], d.get("subtype"))
        for d in demo_config
    )


@pytest.mark.parametrize(
    "message,targets,excluded",
    [
        ("Turn on Porch light", ("porch",), ()),
        ("Turn on Porch lights", ("porch",), ()),
        ("Turn on all light except porch", DEMO_LIGHTS_EXCEPT_PORCH, ("porch",)),
        ("Turn on all lights except porch light", DEMO_LIGHTS_EXCEPT_PORCH, ("porch",)),
        (
            "Turn on all lights except porch lights",
            DEMO_LIGHTS_EXCEPT_PORCH,
            ("porch",),
        ),
        ("Turn on all lights except Porch", DEMO_LIGHTS_EXCEPT_PORCH, ("porch",)),
        ("Turn on Porch light and Desk light", ("desk", "porch"), ()),
    ],
)
def test_demo_device_names_accept_category_qualifiers(
    demo_registry, message, targets, excluded
):
    result = interpret(message, demo_registry)
    assert result.kind == "execute"
    assert len(result.steps) == 1
    assert result.steps[0].action == "on"
    assert result.steps[0].device_ids == targets
    assert result.steps[0].excluded_device_ids == excluded


@pytest.mark.parametrize("name", ["Porch", "Porch Light", "Porch Lights"])
def test_singular_and_plural_qualifiers_identify_the_same_named_light(name):
    registry = Registry([Device("target", name, "Outside", "light")])
    singular = interpret("Turn on Porch light", registry)
    plural = interpret("Turn on Porch lights", registry)
    assert singular == plural
    assert plural.kind == "execute"
    assert plural.steps[0].device_ids == ("target",)


@pytest.mark.parametrize(
    "name,category,subtype,noun",
    [
        ("Reading Corner", "light", None, "light"),
        ("Reading Corner", "light", "lamp", "lamp"),
        ("Air", "fan", None, "fan"),
        ("Coffee", "plug", None, "plug"),
        ("Hall", "light", "ceiling", "ceiling light"),
        ("Salt and Pepper", "light", None, "light"),
    ],
)
@pytest.mark.parametrize("plural", [False, True])
def test_qualifiers_generalize_using_explicit_metadata(
    name, category, subtype, noun, plural
):
    registry = Registry([Device("target", name, "Office", category, subtype)])
    noun = noun + "s" if plural else noun
    result = interpret(f"Turn on the {name} {noun}", registry)
    assert result.kind == "execute"
    assert result.steps[0].device_ids == ("target",)


@pytest.mark.parametrize(
    "category,subtype,noun",
    [
        ("fan", None, "light"),
        ("light", None, "fan"),
        ("light", "ceiling", "lamp"),
        ("light", None, "lamp"),
        (None, None, "light"),
    ],
)
@pytest.mark.parametrize("plural", [False, True])
def test_missing_or_mismatched_classification_cannot_authorize_qualified_commands(
    category, subtype, noun, plural
):
    registry = Registry([Device("target", "Porch", "Outside", category, subtype)])
    noun = noun + "s" if plural else noun
    result = interpret(f"Turn on Porch {noun}", registry)
    assert result.kind == "clarification"
    assert not result.steps


@pytest.mark.parametrize(
    "other_devices",
    [
        [Device("other", "Entry", "Porch", "light")],
        [
            Device("other", "Entry", "Porch", "light"),
            Device("third", "Ceiling", "Porch", "light"),
        ],
        [Device("other", "Porch", "Kitchen", "light")],
    ],
)
@pytest.mark.parametrize(
    "message,reason",
    [
        ("Turn on Porch light", "ambiguous_target"),
        ("Turn on Porch lights", "ambiguous_target"),
        ("Turn on all lights except Porch light", "ambiguous_exclusion"),
        ("Turn on all lights except Porch lights", "ambiguous_exclusion"),
    ],
)
def test_conflicting_rooms_or_duplicate_names_require_clarification(
    other_devices, message, reason
):
    registry = Registry([Device("porch", "Porch", "Outside", "light"), *other_devices])
    result = interpret(message, registry)
    assert result.kind == "clarification"
    assert result.reason == reason
    assert set(result.candidate_device_ids) == set(registry.by_id)
    assert not result.steps
    # An explicit ID continues to identify the device unambiguously.
    assert interpret("Turn on porch", registry).steps[0].device_ids == ("porch",)


@pytest.mark.parametrize(
    "other",
    [Device("other", "Entry", "Porch"), Device("other", "Porch", "Kitchen")],
)
@pytest.mark.parametrize("noun", ["light", "lights"])
def test_unknown_classification_cannot_hide_a_conflicting_interpretation(other, noun):
    registry = Registry([Device("porch", "Porch", "Outside", "light"), other])
    result = interpret(f"Turn on Porch {noun}", registry)
    assert result.kind == "clarification"
    assert result.reason == "unclassified_devices"
    assert not result.steps


@pytest.mark.parametrize("noun", ["light", "lights"])
def test_identical_room_and_device_interpretations_are_unambiguous(noun):
    registry = Registry(
        [
            Device("porch", "Porch", "Porch", "light"),
            Device("fan", "Breeze", "Porch", "fan"),
        ]
    )
    result = interpret(f"Toggle Porch {noun}", registry)
    assert result.kind == "execute"
    assert result.steps[0].device_ids == ("porch",)
    assert result.steps[0].toggle_mode == "individual"


def test_plural_room_scope_still_selects_all_lights_in_that_room():
    registry = Registry(
        [
            Device("entry", "Entry", "Porch", "light"),
            Device("ceiling", "Ceiling", "Porch", "light"),
            Device("fan", "Breeze", "Porch", "fan"),
        ]
    )
    result = interpret("Turn on Porch lights", registry)
    assert result.kind == "execute"
    assert result.steps[0].device_ids == ("ceiling", "entry")
    assert interpret("Turn on Porch light", registry).reason == "ambiguous_target"


def test_qualified_aliases_preserve_exact_full_name_priority():
    registry = Registry(
        [
            Device("short", "Porch", "Outside", "light"),
            Device("full", "Porch Light", "Kitchen", "light"),
        ]
    )
    result = interpret("Turn on Porch Light", registry)
    assert result.kind == "execute"
    assert result.steps[0].device_ids == ("full",)
    # A new plural alias must not arbitrarily choose between two named lights.
    plural = interpret("Turn on Porch lights", registry)
    assert plural.kind == "clarification"
    assert plural.candidate_device_ids == ("full", "short")


@pytest.mark.parametrize("porch_on", [False, True])
@pytest.mark.parametrize("action", ["on", "off"])
@pytest.mark.parametrize("noun", ["light", "lights"])
async def test_qualified_exclusion_never_writes_to_demo_porch(
    demo_config, tmp_path, porch_on, action, noun
):
    configs = [
        dict(d, initial_on=porch_on if d["id"] == "porch" else action != "on")
        for d in demo_config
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
        response = await service.respond(
            f"Turn {action} all lights except Porch {noun}"
        )
        assert response.status == "ok"
        porch = manager._devices["porch"]
        porch.turn_on.assert_not_awaited()
        porch.turn_off.assert_not_awaited()
        assert manager.get_state("porch").on is porch_on
        for id in DEMO_LIGHTS_EXCEPT_PORCH:
            assert manager.get_state(id).on is (action == "on")
            device = manager._devices[id]
            assert device.turn_on.await_count == (action == "on")
            assert device.turn_off.await_count == (action == "off")
    finally:
        await manager.stop_polling()


async def test_ambiguous_qualified_name_prevents_earlier_compound_actions(
    demo_config, tmp_path
):
    manager = DeviceManager(
        [
            *demo_config,
            {
                "id": "entry",
                "name": "Entry",
                "room": "Porch",
                "category": "light",
                "type": "mock",
            },
        ],
        config_path=tmp_path / "devices.json",
    )
    service = AssistantService(
        manager, SimpleNamespace(), SimpleNamespace(), Settings(_env_file=None)
    )
    try:
        response = await service.respond("Turn on Desk, then turn off Porch light")
        assert response.status == "clarification"
        assert response.data["reason"] == "ambiguous_target"
        assert not manager.scheduler.records()
    finally:
        await manager.stop_polling()
