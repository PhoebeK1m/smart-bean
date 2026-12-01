import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.assistant.interpretation import interpret
from app.assistant.service import AssistantService
from app.config import Settings
from app.devices.manager import DeviceManager


@pytest.fixture
async def manager(tmp_path):
    manager = DeviceManager(
        [
            {
                "id": "desk",
                "name": "Desk Lamp",
                "type": "mock",
                "room": "Bedroom",
                "category": "light",
                "subtype": "lamp",
            },
            {
                "id": "fan",
                "name": "Fan",
                "type": "mock",
                "room": "Bedroom",
                "category": "fan",
            },
            {
                "id": "porch",
                "name": "Porch Light",
                "type": "mock",
                "room": "Porch",
                "category": "light",
            },
        ],
        config_path=tmp_path / "devices.json",
    )
    await manager.refresh_all()
    for device in manager._devices.values():
        device.turn_on = AsyncMock(wraps=device.turn_on)
        device.turn_off = AsyncMock(wraps=device.turn_off)
    yield manager
    await manager.stop_polling()


def submit(manager, text):
    result = interpret(text, manager.registry_snapshot())
    assert result.kind == "execute"
    return manager.plans.submit(result.steps, manager.registry_token())


async def test_disjoint_stages_wait_for_prior_completion(manager):
    entered, release = asyncio.Event(), asyncio.Event()
    original = manager._devices["desk"].turn_on

    async def blocked():
        entered.set()
        await release.wait()
        return await original()

    manager._devices["desk"].turn_on = blocked
    handle = submit(manager, "Turn on Desk Lamp, then turn on Porch Light")
    await entered.wait()
    manager._devices["porch"].turn_on.assert_not_awaited()
    release.set()
    result = await handle.wait()
    assert result.status == "completed"
    assert result.commands[0].finished_at <= result.commands[1].started_at


async def test_first_stage_accepted_before_a_following_client_command(manager):
    handle = submit(manager, "Turn on Desk Lamp")
    later = manager.submit_command(["desk"], "off")
    result, last = await asyncio.gather(handle.wait(), later.wait())
    assert result.commands[0].sequence < last.sequence
    assert manager.get_state("desk").on is False


async def test_failed_stage_prevents_later_writes(manager):
    manager._devices["desk"].turn_on.side_effect = RuntimeError("simulated failure")
    result = await submit(manager, "Turn on Desk Lamp, then turn on Porch Light").wait()
    assert result.status == "failed"
    assert len(result.commands) == 1
    manager._devices["porch"].turn_on.assert_not_awaited()


async def test_request_timeout_does_not_abandon_later_stages(manager):
    service = AssistantService(
        manager, SimpleNamespace(), SimpleNamespace(), Settings(_env_file=None)
    )
    service.settings.bean_assistant_timeout = 0.01
    entered, release = asyncio.Event(), asyncio.Event()
    original = manager._devices["desk"].turn_on

    async def blocked():
        entered.set()
        await release.wait()
        return await original()

    manager._devices["desk"].turn_on = blocked
    request = asyncio.create_task(
        service.respond("Turn on Desk Lamp, then turn on Porch Light")
    )
    await entered.wait()
    reply = await request
    assert reply.status == "error"
    handle = manager.plans.active[reply.data["plan_id"]]
    release.set()
    assert (await handle.wait()).status == "completed"
    assert manager.get_state("porch").on


async def test_cancel_drains_active_stage_and_skips_next(manager):
    entered, release = asyncio.Event(), asyncio.Event()
    original = manager._devices["desk"].turn_on

    async def blocked():
        entered.set()
        try:
            await release.wait()
        except asyncio.CancelledError:
            await release.wait()
        return await original()

    manager._devices["desk"].turn_on = blocked
    handle = submit(manager, "Turn on Desk Lamp, then turn on Porch Light")
    await entered.wait()
    assert manager.plans.cancel(handle.id)
    release.set()
    result = await handle.wait()
    assert result.status == "cancelled"
    assert len(result.commands) == 1
    manager._devices["porch"].turn_on.assert_not_awaited()


async def test_registry_change_between_stages_is_not_reinterpreted(manager):
    entered, release = asyncio.Event(), asyncio.Event()
    original = manager._devices["desk"].turn_on

    async def blocked():
        entered.set()
        await release.wait()
        return await original()

    manager._devices["desk"].turn_on = blocked
    handle = submit(manager, "Turn on Desk Lamp, then turn on Porch Light")
    await entered.wait()
    await manager.update_device("porch", {"category": "other"})
    release.set()
    result = await handle.wait()
    assert result.status == "failed"
    assert result.error == "registry_changed"
    assert manager.get_state("desk").on
    assert manager.get_state("porch").on is False


async def test_queued_plan_rejects_changed_registry_before_any_writes(manager):
    lock = manager._locks["desk"]
    await lock.acquire()
    try:
        handle = submit(manager, "Turn on Desk Lamp")
        await manager.update_device("porch", {"name": "New Porch"})
    finally:
        lock.release()
    assert (await handle.wait()).status == "failed"
    manager._devices["desk"].turn_on.assert_not_awaited()


async def test_full_command_validation_precedes_scheduler_acceptance(manager):
    service = AssistantService(
        manager, SimpleNamespace(), SimpleNamespace(), Settings(_env_file=None)
    )
    result = await service.respond("Turn on Desk Lamp, then turn off the garage light")
    assert result.status == "clarification"
    assert not manager.scheduler.records()
    manager._devices["desk"].turn_on.assert_not_awaited()


async def test_category_edit_round_trip_preserves_power_and_blocks_invalid_subtypes(
    manager,
):
    await manager.command("desk", "on")
    state = await manager.update_device("desk", {"category": "other", "subtype": None})
    assert state.on and state.category == "other" and state.subtype is None
    assert manager.get_config("desk")["category"] == "other"
    with pytest.raises(ValueError):
        await manager.update_device("desk", {"subtype": "ceiling"})
    assert manager.get_config("desk")["subtype"] is None


async def test_plan_status_and_cancellation_api(manager):
    import httpx
    from fastapi import FastAPI
    from app.routers.commands import router

    app = FastAPI()
    app.state.device_manager = manager
    app.include_router(router)
    lock = manager._locks["desk"]
    await lock.acquire()
    try:
        handle = submit(manager, "Turn on Desk Lamp, then turn on Porch Light")
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get(f"/api/commands/plans/{handle.id}")
            assert response.json()["step_count"] == 2
            response = await client.delete(f"/api/commands/plans/{handle.id}")
            assert response.status_code == 202
            assert response.json()["cancellation_requested"]
    finally:
        lock.release()
    assert (await handle.wait()).status == "cancelled"
    manager._devices["porch"].turn_on.assert_not_awaited()


async def test_correction_choice_preserves_room_scope_and_never_runs_before_confirmation(
    manager,
):
    service = AssistantService(
        manager, SimpleNamespace(), SimpleNamespace(), Settings(_env_file=None)
    )
    response = await service.respond("Turn on bedrum lights")
    assert response.status == "clarification"
    assert len(response.choices) == 1
    assert not manager.scheduler.records()
    assert (await service.respond(response.choices[0].message)).status == "ok"
    manager._devices["fan"].turn_on.assert_not_awaited()


async def test_shutdown_cancels_owned_plans_and_drains_tasks(manager):
    lock = manager._locks["desk"]
    await lock.acquire()
    try:
        handle = submit(manager, "Turn on Desk Lamp, then turn on Porch Light")
        closing = asyncio.create_task(manager.plans.close())
        await asyncio.sleep(0)
    finally:
        lock.release()
    await closing
    assert (await handle.wait()).status == "cancelled"
    assert not manager.plans.active


async def test_plan_capacity_is_bounded(manager):
    from app.devices.scheduler import QueueFull

    manager.plans.capacity = 1
    lock = manager._locks["desk"]
    await lock.acquire()
    try:
        handle = submit(manager, "Turn on Desk Lamp")
        with pytest.raises(QueueFull):
            submit(manager, "Turn on Porch Light")
    finally:
        lock.release()
    await handle.wait()


async def test_unclassified_scope_does_not_offer_power_shortcuts(manager):
    await manager.update_device("desk", {"category": None, "subtype": None})
    service = AssistantService(
        manager, SimpleNamespace(), SimpleNamespace(), Settings(_env_file=None)
    )
    response = await service.respond("Turn on bedroom lights")
    assert response.status == "clarification"
    assert response.data["reason"] == "unclassified_devices"
    assert response.choices == []
    assert not manager.scheduler.records()
