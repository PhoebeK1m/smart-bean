import asyncio
import json

import pytest

import app.devices.manager as manager_module
from app.devices.manager import DeviceManager, load_device_configs
from app.devices.mock import MockDevice

MOCK_CONFIGS = [
    {"id": "desk", "name": "Desk", "type": "mock", "capabilities": ["switch"], "initial_on": False},
    {"id": "bedroom", "name": "Bedroom", "type": "mock", "capabilities": ["switch"], "initial_on": True},
    {"id": "porch", "name": "Porch", "type": "mock", "capabilities": ["switch"], "simulate_offline": True},
]


async def test_mock_device_toggle_cycles_on_off():
    device = MockDevice(id="x", name="X", capabilities=["switch"])
    state = await device.get_state()
    assert state.online is True
    assert state.on is False

    state = await device.toggle()
    assert state.on is True

    state = await device.toggle()
    assert state.on is False


async def test_mock_device_offline_has_no_on_state():
    device = MockDevice(id="x", name="X", capabilities=["switch"], simulate_offline=True)
    state = await device.get_state()
    assert state.online is False
    assert state.on is None

    # commands on an offline device are no-ops that still report offline
    state = await device.turn_on()
    assert state.online is False
    assert state.on is None


async def test_manager_loads_and_lists_devices():
    manager = DeviceManager(configs=MOCK_CONFIGS)
    await manager.refresh_all()
    states = {s.id: s for s in manager.list_states()}
    assert set(states) == {"desk", "bedroom", "porch"}
    assert states["desk"].on is False
    assert states["bedroom"].on is True
    assert states["porch"].online is False


async def test_manager_command_toggles_and_updates_cache():
    manager = DeviceManager(configs=MOCK_CONFIGS)
    await manager.refresh_all()

    new_state = await manager.command("desk", "toggle")
    assert new_state.on is True
    assert manager.get_state("desk").on is True

    new_state = await manager.command("desk", "off")
    assert new_state.on is False


async def test_manager_serializes_concurrent_commands_per_device():
    manager = DeviceManager(configs=MOCK_CONFIGS)
    await manager.refresh_all()

    # Fire two toggles concurrently; the per-device lock means they apply in
    # order rather than racing, so the net effect is a predictable no-op.
    results = await asyncio.gather(
        manager.command("desk", "toggle"),
        manager.command("desk", "toggle"),
    )
    assert results[0].on != results[1].on
    assert manager.get_state("desk").on == results[1].on


def test_load_device_configs_skips_disabled_and_keeps_known_entries(tmp_path):
    path = tmp_path / "devices.json"
    path.write_text(
        json.dumps(
            [
                {"id": "a", "name": "A", "type": "mock"},
                {"id": "b", "name": "B", "type": "tuya", "disabled": True},
                {"_comment": "no id, should be dropped by the id filter"},
            ]
        )
    )
    entries = load_device_configs(path)
    assert [e["id"] for e in entries] == ["a", "b"]

    manager = DeviceManager(configs=entries)
    assert manager.has_device("a")
    assert not manager.has_device("b")  # disabled entry never gets built


async def test_add_device_persists_and_reports_state(tmp_path, monkeypatch):
    config_path = tmp_path / "devices.json"
    monkeypatch.setattr(manager_module, "DEVICES_CONFIG_PATH", config_path)

    manager = DeviceManager(configs=list(MOCK_CONFIGS))
    await manager.refresh_all()

    state = await manager.add_device({"id": "hallway", "name": "Hallway", "type": "mock", "room": "HALL"})
    assert state.room == "HALL"
    assert state.online is True
    assert manager.has_device("hallway")

    saved = json.loads(config_path.read_text())
    assert len(saved) == len(MOCK_CONFIGS) + 1
    assert any(e["id"] == "hallway" for e in saved)


async def test_add_device_dedupes_colliding_id(tmp_path, monkeypatch):
    monkeypatch.setattr(manager_module, "DEVICES_CONFIG_PATH", tmp_path / "devices.json")

    manager = DeviceManager(configs=list(MOCK_CONFIGS))
    await manager.refresh_all()

    state = await manager.add_device({"id": "desk", "name": "Second Desk", "type": "mock"})
    assert state.id == "desk-2"


async def test_remove_device_clears_state_and_persists(tmp_path, monkeypatch):
    config_path = tmp_path / "devices.json"
    monkeypatch.setattr(manager_module, "DEVICES_CONFIG_PATH", config_path)

    manager = DeviceManager(configs=list(MOCK_CONFIGS))
    await manager.refresh_all()

    await manager.remove_device("desk")
    assert not manager.has_device("desk")
    assert manager.get_state("desk") is None

    saved = json.loads(config_path.read_text())
    assert all(e["id"] != "desk" for e in saved)


async def test_remove_unknown_device_raises_keyerror():
    manager = DeviceManager(configs=list(MOCK_CONFIGS))
    with pytest.raises(KeyError):
        await manager.remove_device("nope")


ROOM_CONFIGS = [
    {"id": "lamp1", "name": "Lamp 1", "type": "mock", "room": "LIVING ROOM", "initial_on": False},
    {"id": "lamp2", "name": "Lamp 2", "type": "mock", "room": "LIVING ROOM", "initial_on": False},
    {"id": "lamp3", "name": "Lamp 3", "type": "mock", "room": "LIVING ROOM", "simulate_offline": True},
    {"id": "other", "name": "Other", "type": "mock", "room": "OFFICE", "initial_on": False},
]


async def test_command_room_toggle_turns_all_on_when_all_off():
    manager = DeviceManager(configs=list(ROOM_CONFIGS))
    await manager.refresh_all()

    results = await manager.command_room("LIVING ROOM", "toggle")
    assert {s.id for s in results} == {"lamp1", "lamp2", "lamp3"}
    assert manager.get_state("lamp1").on is True
    assert manager.get_state("lamp2").on is True
    # the offline device in the room is commanded too but stays unreachable
    assert manager.get_state("lamp3").online is False
    # a device in a different room is untouched
    assert manager.get_state("other").on is False


async def test_command_room_toggle_turns_all_off_when_all_on():
    manager = DeviceManager(configs=list(ROOM_CONFIGS))
    await manager.refresh_all()
    await manager.command_room("LIVING ROOM", "on")

    results = await manager.command_room("LIVING ROOM", "toggle")
    assert all(s.on is False for s in results if s.online)


async def test_command_room_toggle_from_mixed_state_turns_all_on():
    manager = DeviceManager(configs=list(ROOM_CONFIGS))
    await manager.refresh_all()
    await manager.command("lamp1", "on")  # lamp1 on, lamp2 off -> mixed

    results = await manager.command_room("LIVING ROOM", "toggle")
    assert all(s.on is True for s in results if s.online)


async def test_command_room_unknown_room_raises_keyerror():
    manager = DeviceManager(configs=list(ROOM_CONFIGS))
    await manager.refresh_all()
    with pytest.raises(KeyError):
        await manager.command_room("NO SUCH ROOM", "toggle")
