"""Deterministic regressions for the approved concurrency contract."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from app.assistant.models import Command
from app.assistant.service import AssistantService
from app.config import Settings
from app.devices import manager as manager_module
from app.devices.manager import DeviceManager
from app.devices.mock import MockDevice


def configs(*ids):
    return [{"id": id, "name": id, "type": "mock", "room": "Test"} for id in ids]


async def checkpoint():
    """Let already-ready tasks run; elapsed time never determines an assertion."""
    ready = asyncio.Event()
    asyncio.get_running_loop().call_soon(ready.set)
    await ready.wait()


@pytest.mark.parametrize("count, expected", [(2, False), (100, False), (101, True)])
async def test_individual_toggle_parity(count, expected):
    manager = DeviceManager(configs("a"))
    await manager.refresh_all()
    read = manager._devices["a"].get_state

    async def delayed_read():
        snapshot = await read()
        await checkpoint()
        return snapshot

    manager._devices["a"].get_state = delayed_read
    async with asyncio.timeout(5):
        results = await asyncio.gather(
            *(manager.command("a", "toggle") for _ in range(count))
        )
    assert len(results) == count
    assert manager.get_state("a").on is expected
    assert manager._devices["a"]._on is expected


@pytest.mark.parametrize("count", [2, 100])
async def test_concurrent_room_toggles(count):
    manager = DeviceManager(configs("a", "b"))
    await manager.refresh_all()
    start = asyncio.Event()

    async def toggle():
        await start.wait()
        return await manager.command_room("Test", "toggle")

    async with asyncio.timeout(5):
        pending = asyncio.gather(*(toggle() for _ in range(count)))
        await checkpoint()
        start.set()
        await pending
    assert {s.id: s.on for s in manager.list_states()} == {"a": False, "b": False}


async def test_poll_batch_cannot_overwrite_completed_command():
    manager = DeviceManager(configs("a", "b"))
    await manager.refresh_all()
    a_read, b_read = manager._devices["a"].get_state, manager._devices["b"].get_state
    captured, entered, release = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def capture_a():
        snapshot = await a_read()
        captured.set()
        return snapshot

    async def delay_b():
        snapshot = await b_read()
        entered.set()
        await release.wait()
        return snapshot

    manager._devices["a"].get_state = capture_a
    manager._devices["b"].get_state = delay_b
    async with asyncio.timeout(5):
        polling = asyncio.create_task(manager.refresh_all())
        try:
            await captured.wait()
            await entered.wait()
            assert (await manager.command("a", "on")).on is True
        finally:
            release.set()
            await polling
    assert manager._devices["a"]._on is True
    assert manager.get_state("a").on is True


async def test_assistant_confirmation_cannot_be_overtaken():
    manager = DeviceManager(configs("a"))
    await manager.refresh_all()
    service = AssistantService(manager, None, None, Settings(_env_file=None))
    entered, release, queued = asyncio.Event(), asyncio.Event(), asyncio.Event()
    write = manager._devices["a"].turn_on

    async def gated_on():
        entered.set()
        await release.wait()
        return await write()

    async def later_off():
        queued.set()
        return await manager.command("a", "off")

    manager._devices["a"].turn_on = gated_on
    async with asyncio.timeout(5):
        first = asyncio.create_task(
            service.execute(Command(tool="set_device", target="a", on=True))
        )
        await entered.wait()
        second = asyncio.create_task(later_off())
        await queued.wait()
        release.set()
        response, final = await asyncio.gather(first, second)
    assert final.on is False
    assert response.status == "ok", response.text


async def test_initial_add_observation_owns_device_until_published(monkeypatch):
    manager = DeviceManager([])
    device = MockDevice("a", "a", ["switch"])
    captured, release = asyncio.Event(), asyncio.Event()
    read = device.get_state
    write = AsyncMock(wraps=device.turn_on)
    device.turn_on = write

    async def initial_read():
        snapshot = await read()
        captured.set()
        await release.wait()
        return snapshot

    device.get_state = initial_read
    monkeypatch.setattr(manager, "_make_device", lambda *args, **kwargs: device)
    monkeypatch.setattr(manager_module, "save_device_configs", lambda *args: None)
    async with asyncio.timeout(5):
        adding = asyncio.create_task(manager.add_device(configs("a")[0]))
        await captured.wait()
        command = asyncio.create_task(manager.command("a", "on"))
        await checkpoint()
        try:
            write.assert_not_awaited()
        finally:
            release.set()
            await asyncio.gather(adding, command)
    assert manager.get_state("a").on is True


async def test_queued_command_cannot_control_replacement(monkeypatch):
    manager = DeviceManager(configs("a"))
    await manager.refresh_all()
    monkeypatch.setattr(manager_module, "save_device_configs", lambda *args: None)
    async with asyncio.timeout(5):
        async with manager._locks["a"]:
            queued = asyncio.create_task(manager.command("a", "on"))
            await checkpoint()
            await manager.remove_device("a")
            await manager.add_device(configs("a")[0])
        await asyncio.gather(queued, return_exceptions=True)
    assert manager._devices["a"]._on is False


async def test_independent_commands_overlap():
    manager = DeviceManager(configs("a", "b"))
    await manager.refresh_all()
    entered = {id: asyncio.Event() for id in ("a", "b")}
    release = asyncio.Event()

    def gate(id):
        write = manager._devices[id].turn_on

        async def turn_on():
            entered[id].set()
            await release.wait()
            return await write()

        return turn_on

    for id in entered:
        manager._devices[id].turn_on = gate(id)
    async with asyncio.timeout(5):
        pending = asyncio.gather(manager.command("a", "on"), manager.command("b", "on"))
        try:
            await entered["a"].wait()
            await entered["b"].wait()
        finally:
            release.set()
            results = await pending
    assert all(state.on for state in results)
