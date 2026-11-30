import asyncio
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI

from app.devices.manager import DeviceManager
from app.devices.scheduler import CommandScheduler, QueueFull, SchedulerClosed
from app.routers import commands, devices, rooms
from tests.test_concurrency import checkpoint, configs


async def test_group_reserves_every_member_before_later_individual():
    manager = DeviceManager(configs("a", "b", "c", "d"))
    await manager.refresh_all()
    entered, release = asyncio.Event(), asyncio.Event()
    write = manager._devices["a"].turn_on

    async def blocked():
        entered.set()
        await release.wait()
        return await write()

    manager._devices["a"].turn_on = blocked
    manager._devices["d"].turn_off = AsyncMock(wraps=manager._devices["d"].turn_off)
    group = manager.submit_command(["d", "c", "b", "a"], "on")
    individual = manager.submit_command(["d"], "off")
    overlap = manager.submit_command(["b", "a"], "off")
    async with asyncio.timeout(2):
        await entered.wait()
        await checkpoint()
        manager._devices["d"].turn_off.assert_not_awaited()
        release.set()
        records = await asyncio.gather(group.wait(), individual.wait(), overlap.wait())
    assert all(r.status == "completed" for r in records)
    assert {s.id: s.on for s in manager.list_states()} == {
        "a": False,
        "b": False,
        "c": True,
        "d": False,
    }


async def test_readback_mismatch_is_failed_and_cache_contains_observed_state():
    manager = DeviceManager(configs("a"))
    await manager.refresh_all()
    device = manager._devices["a"]
    device.turn_on = AsyncMock(
        return_value=device._state().model_copy(update={"on": True})
    )
    result = await manager.submit_command(["a"], "on").wait()
    assert result.status == "failed"
    assert result.results[0].error == "unconfirmed"
    assert result.results[0].state.on is False
    assert manager.get_state("a").on is False
    device.turn_on.assert_awaited_once()


async def test_group_does_not_send_power_to_non_switch_device():
    manager = DeviceManager(configs("a", "b"))
    manager._devices["b"].capabilities = []
    manager._devices["b"].turn_on = AsyncMock()
    await manager.refresh_all()
    result = await manager.submit_command(["a", "b"], "on").wait()
    assert result.status == "failed"
    assert [r.status for r in result.results] == ["completed", "failed"]
    assert result.results[1].error == "unsupported_capability"
    manager._devices["b"].turn_on.assert_not_awaited()


async def test_unknown_toggle_never_writes_and_room_reports_offline_member():
    manager = DeviceManager(configs("a", "b"))
    manager._devices["b"]._offline = True
    manager._devices["b"].turn_on = AsyncMock(wraps=manager._devices["b"].turn_on)
    await manager.refresh_all()
    result = await manager.submit_command(["b"], "toggle").wait()
    assert result.status == "failed"
    assert not result.results[0].attempted
    manager._devices["b"].turn_on.assert_not_awaited()
    group = await manager.submit_command(["a", "b"], "toggle", room_toggle=True).wait()
    assert [r.status for r in group.results] == ["completed", "failed"]
    assert manager.get_state("a").on is True
    assert manager.get_state("b").on is None


async def test_cache_snapshots_cannot_be_mutated_by_consumers():
    manager = DeviceManager(configs("a"))
    await manager.refresh_all()
    snapshot = manager.get_state("a")
    snapshot.on = True
    snapshot.capabilities.clear()
    listed = manager.list_states()
    listed[0].name = "Changed"
    actual = manager.get_state("a")
    assert actual.on is False
    assert actual.capabilities == ["switch"]
    assert actual.name == "a"


async def test_http_request_cancellation_does_not_cancel_device_execution():
    manager = DeviceManager(configs("a"))
    await manager.refresh_all()
    entered, release = asyncio.Event(), asyncio.Event()
    write = manager._devices["a"].turn_on

    async def blocked():
        entered.set()
        await release.wait()
        return await write()

    manager._devices["a"].turn_on = blocked
    app = FastAPI()
    app.state.device_manager = manager
    app.include_router(devices.router)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://bean"
    ) as client:
        async with asyncio.timeout(2):
            request = asyncio.create_task(client.post("/api/devices/a/on"))
            await entered.wait()
            handle = next(iter(manager.scheduler._active.values()))
            request.cancel()
            with pytest.raises(asyncio.CancelledError):
                await request
            release.set()
            assert (await handle.wait()).status == "completed"
            assert (await client.get("/api/devices/a")).json()["on"] is True


def test_demo_uses_temporary_config_and_rejects_physical_devices(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app.devices import manager as manager_module
    from evaluation.demo import app

    household = tmp_path / "household.json"
    household.write_text("[]")
    monkeypatch.setattr(manager_module, "DEVICES_CONFIG_PATH", household)
    with TestClient(app) as client:
        assert client.get("/").status_code == 200
        assert client.post("/api/devices/desk/on").json()["on"] is True
        assert (
            client.patch("/api/devices/desk", json={"name": "Demo"}).status_code == 200
        )
        assert client.delete("/api/devices/porch").status_code == 204
        assert (
            client.post(
                "/api/devices", json={"name": "Synthetic", "type": "mock"}
            ).status_code
            == 201
        )
        assert (
            client.post(
                "/api/devices",
                json={
                    "name": "Physical",
                    "type": "tuya",
                    "dev_id": "fake",
                    "address": "192.0.2.1",
                    "local_key_env": "BEAN_TUYA_KEY_TEST",
                },
            ).status_code
            == 400
        )
    assert household.read_text() == "[]"


async def test_acceptance_order_and_independent_progress():
    scheduler = CommandScheduler()
    entered, release = asyncio.Event(), asyncio.Event()
    log = []

    def operation(label, block=False):
        async def run(record):
            log.append(label)
            if block:
                entered.set()
                await release.wait()
            for result in record.results:
                result.status = "completed"

        return run

    first = scheduler.submit(["a"], "on", operation(1, True))
    second = scheduler.submit(["a"], "off", operation(2))
    independent = scheduler.submit(["b"], "on", operation(3))
    async with asyncio.timeout(2):
        await entered.wait()
        assert (await independent.wait()).status == "completed"
        assert scheduler.get(first.id).status == "running"
        assert scheduler.get(second.id).status == "queued"
        assert log == [1, 3]
        release.set()
        records = await asyncio.gather(first.wait(), second.wait())
    assert log == [1, 3, 2]
    assert [r.sequence for r in records] == [1, 2]
    assert len({first.id, second.id, independent.id}) == 3
    snapshot = scheduler.get(first.id)
    snapshot.results[0].status = "failed"
    assert scheduler.get(first.id).results[0].status == "completed"


async def test_cancelled_group_keeps_dependency_on_earlier_device():
    manager = DeviceManager(configs("a", "b"))
    await manager.refresh_all()
    entered, release = asyncio.Event(), asyncio.Event()
    write = manager._devices["a"].turn_on

    async def blocked():
        entered.set()
        await release.wait()
        return await write()

    manager._devices["a"].turn_on = blocked
    b_write = manager._devices["b"].turn_on = AsyncMock(
        wraps=manager._devices["b"].turn_on
    )
    first = manager.submit_command(["a"], "on")
    middle = manager.submit_command(["b", "a"], "off")
    last = manager.submit_command(["b"], "on")
    async with asyncio.timeout(2):
        await entered.wait()
        assert manager.scheduler.cancel(middle.id)
        assert not manager.scheduler.cancel(middle.id)
        await checkpoint()
        b_write.assert_not_awaited()
        release.set()
        records = await asyncio.gather(first.wait(), middle.wait(), last.wait())
    assert [r.status for r in records] == ["completed", "cancelled", "completed"]
    assert all(not r.attempted for r in records[1].results)
    b_write.assert_awaited_once()


async def test_cancel_waiter_does_not_cancel_accepted_command():
    manager = DeviceManager(configs("a"))
    await manager.refresh_all()
    entered, release = asyncio.Event(), asyncio.Event()
    write = manager._devices["a"].turn_on

    async def blocked():
        entered.set()
        await release.wait()
        return await write()

    manager._devices["a"].turn_on = blocked
    handle = manager.submit_command(["a"], "on")
    waiter = asyncio.create_task(handle.wait())
    async with asyncio.timeout(2):
        await entered.wait()
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
        assert manager.scheduler.get(handle.id).status == "running"
        release.set()
        assert (await handle.wait()).status == "completed"
    assert manager.get_state("a").on is True


async def test_running_cancellation_drains_before_releasing_ownership():
    manager = DeviceManager(configs("a", "b"))
    await manager.refresh_all()
    entered, draining, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    a = manager._devices["a"]

    async def uncancellable_io():
        a._on = True  # Physical side effect precedes acknowledgement.
        entered.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            draining.set()
            await release.wait()
            raise

    a.turn_on = uncancellable_io
    a.turn_off = AsyncMock(wraps=a.turn_off)
    first = manager.submit_command(["a"], "on")
    successor = manager.submit_command(["a"], "off")
    async with asyncio.timeout(2):
        await entered.wait()
        manager.scheduler.cancel(first.id)
        await draining.wait()
        assert not manager.scheduler.cancel(first.id)
        assert manager.scheduler.get(first.id).status == "running"
        assert (await manager.submit_command(["b"], "on").wait()).status == "completed"
        a.turn_off.assert_not_awaited()
        release.set()
        result = await first.wait()
        assert result.status == "cancelled"
        assert result.results[0].uncertain
        assert result.results[0].state.on is None
        assert (await successor.wait()).status == "completed"
    a.turn_off.assert_awaited_once()


async def test_timeout_does_not_block_other_devices_and_successor_recovers():
    manager = DeviceManager(configs("a", "b"), command_timeout=0.03)
    await manager.refresh_all()
    entered = asyncio.Event()

    async def timeout():
        entered.set()
        await asyncio.Event().wait()

    manager._devices["a"].turn_on = timeout
    first = manager.submit_command(["a"], "on")
    async with asyncio.timeout(2):
        await entered.wait()
        other = await manager.submit_command(["b"], "on").wait()
        assert other.status == "completed"
        failed = await first.wait()
        assert (failed.status, failed.error) == ("failed", "timeout")
        assert failed.results[0].uncertain
        assert (await manager.submit_command(["a"], "off").wait()).status == "completed"


async def test_partial_failure_preserves_success_and_never_retries():
    manager = DeviceManager(configs("a", "b"))
    await manager.refresh_all()
    for device in manager._devices.values():
        device.turn_on = AsyncMock(wraps=device.turn_on)
    manager._devices["b"].turn_on.side_effect = RuntimeError(
        "private transport details"
    )
    result = await manager.submit_command(["a", "b"], "toggle").wait()
    assert result.status == "failed"
    assert [r.status for r in result.results] == ["completed", "failed"]
    assert result.results[1].uncertain
    assert "private" not in result.model_dump_json()
    for device in manager._devices.values():
        device.turn_on.assert_awaited_once()
    assert manager.get_state("a").on is True
    assert manager.get_state("b").on is None
    assert (
        await manager.submit_command(["a", "b"], "off").wait()
    ).status == "completed"


async def test_capacity_history_exception_and_shutdown():
    scheduler = CommandScheduler(capacity=2, history_limit=1)
    entered, release = asyncio.Event(), asyncio.Event()

    async def blocked(record):
        entered.set()
        await release.wait()
        raise RuntimeError("private details")

    first = scheduler.submit(["a"], "on", blocked)
    second = scheduler.submit(["a"], "off", blocked)
    with pytest.raises(QueueFull):
        scheduler.submit(["b"], "on", blocked)
    async with asyncio.timeout(2):
        await entered.wait()
        release.set()
        results = await asyncio.gather(first.wait(), second.wait())
    assert all(r.status == "failed" for r in results)
    assert all(r.error == "execution_error" for r in results)
    assert scheduler.get(first.id) is None
    assert scheduler.get(second.id).sequence == 2
    await scheduler.close()
    with pytest.raises(SchedulerClosed):
        scheduler.submit(["a"], "on", blocked)


async def test_shutdown_cancels_pending_work():
    manager = DeviceManager(configs("a"))
    entered = asyncio.Event()

    async def blocked():
        entered.set()
        await asyncio.Event().wait()

    manager._devices["a"].turn_on = blocked
    first = manager.submit_command(["a"], "on")
    second = manager.submit_command(["a"], "toggle")
    async with asyncio.timeout(2):
        await entered.wait()
        await manager.stop_polling()
    assert (await first.wait()).status == "cancelled"
    assert (await second.wait()).status == "cancelled"
    assert not manager._locks["a"].locked()


async def test_api_submission_status_capacity_and_cancel():
    manager = DeviceManager(configs("a"), command_capacity=1)
    await manager.refresh_all()
    entered = asyncio.Event()

    async def blocked():
        entered.set()
        await asyncio.Event().wait()

    manager._devices["a"].turn_on = blocked
    app = FastAPI()
    app.state.device_manager = manager
    for module in (commands, devices, rooms):
        app.include_router(module.router)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://bean"
    ) as client:
        submitted = await client.post(
            "/api/commands", json={"room": "Test", "action": "on"}
        )
        assert submitted.status_code == 202
        id = submitted.json()["id"]
        async with asyncio.timeout(2):
            await entered.wait()
            assert (await client.get(f"/api/commands/{id}")).json()[
                "status"
            ] == "running"
            assert (await client.post("/api/devices/a/off")).status_code == 429
            assert (await client.delete(f"/api/commands/{id}")).json()[
                "cancellation_requested"
            ]
            await manager.stop_polling()
        assert (await client.get(f"/api/commands/{id}")).json()["status"] == "cancelled"
        assert (await client.get("/api/commands/unknown")).status_code == 404
        assert (
            await client.post(
                "/api/commands",
                json={"device_ids": ["a"], "room": "Test", "action": "on"},
            )
        ).status_code == 422
