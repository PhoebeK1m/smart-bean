"""Production pending-state coalescing: observed writes and ordering boundaries."""

import asyncio
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI

from app.devices.manager import DeviceManager
from app.devices.scheduler import CommandScheduler, QueueFull
from app.routers import commands
from tests.test_concurrency import checkpoint, configs


@pytest.mark.parametrize("actions", [("on", "off"), ("on", "on"), ("off", "on", "off")])
async def test_pending_explicit_state_burst_executes_only_last(actions):
    manager = DeviceManager(configs("a"))
    await manager.refresh_all()
    device = manager._devices["a"]
    device.turn_on = AsyncMock(wraps=device.turn_on)
    device.turn_off = AsyncMock(wraps=device.turn_off)
    handles = [
        manager.submit_command(["a"], action, coalesce_pending=True)
        for action in actions
    ]
    records = await asyncio.gather(*(h.wait() for h in handles))
    assert [r.status for r in records] == ["superseded"] * (len(actions) - 1) + [
        "completed"
    ]
    assert device.turn_on.await_count + device.turn_off.await_count == 1
    assert manager.get_state("a").on is (actions[-1] == "on")
    for index, record in enumerate(records[:-1]):
        assert record.superseded_by == handles[index + 1].id
        assert record.started_at is None
        assert not record.results[0].attempted
        assert record.results[0].state is None
    await manager.stop_polling()


@pytest.mark.parametrize(
    "barrier_targets,barrier_action,opt_in",
    [
        (["a"], "toggle", True),
        (["a", "b"], "off", True),
        (
            ["a"],
            "off",
            False,
        ),  # Legacy/plan work must execute even among explicit requests.
    ],
)
async def test_intervening_overlap_is_a_barrier(
    barrier_targets, barrier_action, opt_in
):
    manager = DeviceManager(configs("a", "b"))
    await manager.refresh_all()
    first = manager.submit_command(["a"], "on", coalesce_pending=True)
    middle = manager.submit_command(
        barrier_targets, barrier_action, coalesce_pending=opt_in
    )
    last = manager.submit_command(["a"], "off", coalesce_pending=True)
    records = await asyncio.gather(first.wait(), middle.wait(), last.wait())
    assert all(r.status == "completed" for r in records)
    assert all(r.superseded_by is None for r in records)
    assert records[0].results[0].state.on is True
    assert records[-1].results[0].state.on is False
    await manager.stop_polling()


async def test_running_write_drains_before_replacement_and_other_device_progresses():
    manager = DeviceManager(configs("a", "b"))
    await manager.refresh_all()
    entered, release = asyncio.Event(), asyncio.Event()
    device = manager._devices["a"]
    original_on = device.turn_on

    async def blocked():
        entered.set()
        await release.wait()
        return await original_on()

    device.turn_on = AsyncMock(side_effect=blocked)
    device.turn_off = AsyncMock(wraps=device.turn_off)
    first = manager.submit_command(["a"], "on", coalesce_pending=True)
    try:
        async with asyncio.timeout(2):
            await entered.wait()
            middle = manager.submit_command(["a"], "on", coalesce_pending=True)
            last = manager.submit_command(["a"], "off", coalesce_pending=True)
            other = manager.submit_command(["b"], "on", coalesce_pending=True)
            assert (await other.wait()).status == "completed"
            await checkpoint()
            assert not middle._done.done()
            device.turn_off.assert_not_awaited()
            release.set()
            records = await asyncio.gather(first.wait(), middle.wait(), last.wait())
        assert [r.status for r in records] == ["completed", "superseded", "completed"]
        device.turn_on.assert_awaited_once()
        device.turn_off.assert_awaited_once()
    finally:
        release.set()
        await manager.stop_polling()


@pytest.mark.parametrize("cancel", [False, True])
async def test_replacement_failure_or_cancellation_does_not_resurrect_old_intent(
    cancel,
):
    manager = DeviceManager(configs("a"))
    await manager.refresh_all()
    device = manager._devices["a"]
    device.turn_on = AsyncMock(wraps=device.turn_on)
    device.turn_off = AsyncMock(side_effect=RuntimeError("failure"))
    old = manager.submit_command(["a"], "on", coalesce_pending=True)
    new = manager.submit_command(["a"], "off", coalesce_pending=True)
    if cancel:
        manager.scheduler.cancel(new.id)
    previous, replacement = await asyncio.gather(old.wait(), new.wait())
    assert previous.status == "superseded"
    assert replacement.status == ("cancelled" if cancel else "failed")
    device.turn_on.assert_not_awaited()
    assert not device._on
    await manager.stop_polling()


async def test_full_queue_rejection_does_not_supersede_accepted_work():
    scheduler = CommandScheduler(capacity=1)

    async def execute(record):
        record.results[0].status = "completed"

    old = scheduler.submit(["a"], "on", execute, coalesce_pending=True)
    with pytest.raises(QueueFull):
        scheduler.submit(["a"], "off", execute, coalesce_pending=True)
    result = await old.wait()
    assert result.status == "completed"
    assert result.superseded_by is None
    await scheduler.close()


async def test_identical_room_sets_coalesce_but_partial_overlap_does_not():
    manager = DeviceManager(configs("a", "b"))
    await manager.refresh_all()
    first = manager.submit_command(["a", "b"], "on", coalesce_pending=True)
    second = manager.submit_command(["b", "a"], "off", coalesce_pending=True)
    third = manager.submit_command(["a"], "on", coalesce_pending=True)
    records = await asyncio.gather(first.wait(), second.wait(), third.wait())
    assert [r.status for r in records] == ["superseded", "completed", "completed"]
    assert manager.get_state("a").on is True
    assert manager.get_state("b").on is False
    await manager.stop_polling()


async def test_api_reports_superseded_receipt_and_confirmed_replacement():
    manager = DeviceManager(configs("a"))
    await manager.refresh_all()
    app = FastAPI()
    app.state.device_manager = manager
    app.include_router(commands.router)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://bean"
    ) as client:
        # ASGI submit has no I/O await, so both receipts precede dispatch.
        old = await client.post(
            "/api/commands", json={"device_ids": ["a"], "action": "on"}
        )
        new = await client.post(
            "/api/commands", json={"device_ids": ["a"], "action": "off"}
        )
        assert old.status_code == new.status_code == 202
        await manager.scheduler._active[new.json()["id"]].wait()
        result = (await client.get("/api/commands/" + old.json()["id"])).json()
        assert result["status"] == "superseded"
        assert result["superseded_by"] == new.json()["id"]
        assert not result["results"][0]["attempted"]
        replacement = (await client.get("/api/commands/" + new.json()["id"])).json()
        assert replacement["status"] == "completed"
        assert replacement["results"][0]["state"]["on"] is False
    await manager.stop_polling()
