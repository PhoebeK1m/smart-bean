"""Common, manually specified scenarios; differences in strategy contracts are explicit."""

import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI, HTTPException

from evaluation.experiment_api import ExperimentSession, router
from evaluation.strategies import StrategyLab

VARIANTS = [
    ("baseline", 0),
    ("fresh", 0),
    ("desired", 0),
    *(("coalesce", ms) for ms in (0, 25, 50, 100)),
]
SCENARIOS = json.loads(
    (Path(__file__).parent / "fixtures/strategy_scenarios.json").read_text()
)


@asynccontextmanager
async def laboratory(strategy, window=0):
    lab = StrategyLab(strategy, window, read_ms=0, write_ms=0, confirm_ms=0)
    await lab.initialize()
    try:
        yield lab
    finally:
        await lab.close()


@pytest.mark.parametrize("strategy,window", VARIANTS)
@pytest.mark.parametrize(
    "scenario", SCENARIOS, ids=[case["name"] for case in SCENARIOS]
)
async def test_shared_sequences(strategy, window, scenario):
    async with laboratory(strategy, window) as lab:
        records = [
            lab.submit(["desk"], action)
            for action in scenario["actions"] * scenario["repeat"]
        ]
        results = await asyncio.gather(*(lab.wait(record["id"]) for record in records))
        assert all(record["status"] in {"completed", "coalesced"} for record in results)
        assert lab.devices["desk"].physical is scenario["final"]
        assert lab.manager.get_state("desk").on is scenario["final"]
        assert [record["sequence"] for record in records] == list(
            range(1, len(records) + 1)
        )
        assert lab.devices["desk"].applied_writes == (
            scenario["ideal_writes"] if strategy == "coalesce" else len(records)
        )
        if strategy == "coalesce":
            assert lab.devices["desk"].reads == 2
            assert len(lab.batches) == 1
            if len(records) > 1:
                assert all(
                    record["physical_execution"] == "shared batch"
                    and record["status"] == "coalesced"
                    for record in results
                )


@pytest.mark.parametrize("strategy,window", VARIANTS)
@pytest.mark.parametrize("room", [False, True])
async def test_unobserved_external_change(strategy, window, room):
    async with laboratory(strategy, window) as lab:
        ids = ["desk", "bedside"] if room else ["desk"]
        for id in ids:
            lab.devices[id].external_change(True)
            assert lab.manager.get_state(id).on is False
        result = await lab.wait(lab.submit(ids, "toggle", room_toggle=room)["id"])
        assert result["status"] == "completed"
        # Desired semantics intentionally toggle intent; baseline rooms use cache.
        expected = strategy == "desired" or (strategy == "baseline" and room)
        assert all(lab.devices[id].physical is expected for id in ids)


@pytest.mark.parametrize("strategy,window", VARIANTS)
async def test_arrival_during_dispatch_never_cancels_inflight_write(strategy, window):
    async with laboratory(strategy, window) as lab:
        device = lab.devices["desk"]
        device.write_gate = asyncio.Event()
        first = lab.submit(["desk"], "on")
        async with asyncio.timeout(3):
            try:
                await device.write_entered.wait()
                second = lab.submit(["desk"], "toggle")
                assert len(lab._active) == 2
                assert device.applied_writes == 0
            finally:
                device.write_gate.set()
            await asyncio.gather(lab.wait(first["id"]), lab.wait(second["id"]))
        assert device.physical is False
        assert device.applied_writes == 2
        if strategy == "coalesce":
            assert len(lab.batches) == 2


@pytest.mark.parametrize("strategy,window", VARIANTS)
async def test_overlapping_room_and_individual_reserve_whole_group(strategy, window):
    async with laboratory(strategy, window) as lab:
        device = lab.devices["desk"]
        device.write_gate = asyncio.Event()
        room = lab.submit(["desk", "bedside"], "on", room_toggle=True)
        async with asyncio.timeout(3):
            try:
                await device.write_entered.wait()
                individual = lab.submit(["bedside"], "off")
                independent = lab.submit(["porch"], "on")
                assert (await lab.wait(independent["id"]))["status"] == "completed"
                assert not lab._done[individual["id"]].done()
            finally:
                device.write_gate.set()
            await asyncio.gather(lab.wait(room["id"]), lab.wait(individual["id"]))
        assert {id: device.physical for id, device in lab.devices.items()} == {
            "desk": True,
            "bedside": False,
            "porch": True,
        }


@pytest.mark.parametrize("strategy,window", VARIANTS)
async def test_unavailable_room_toggle_has_explicit_policy(strategy, window):
    async with laboratory(strategy, window) as lab:
        lab.devices["bedside"].online = False
        result = await lab.wait(
            lab.submit(["desk", "bedside"], "toggle", room_toggle=True)["id"]
        )
        assert result["status"] == "failed"
        assert lab.devices["bedside"].physical is False
        assert lab.devices["desk"].physical is (strategy in {"baseline", "desired"})
        if strategy in {"fresh", "coalesce"}:
            assert sum(device.write_attempts for device in lab.devices.values()) == 0


@pytest.mark.parametrize("strategy,window", VARIANTS)
async def test_failed_write_then_toggle_exposes_desired_state_tradeoff(
    strategy, window
):
    async with laboratory(strategy, window) as lab:
        device = lab.devices["desk"]
        device.fail_writes = 1
        first = await lab.wait(lab.submit(["desk"], "toggle")["id"])
        assert first["status"] == "failed"
        assert device.physical is False
        assert device.write_attempts == 1
        second = await lab.wait(lab.submit(["desk"], "toggle")["id"])
        assert second["status"] == "completed"
        assert device.physical is (strategy != "desired")


@pytest.mark.parametrize("strategy,window", VARIANTS)
async def test_delayed_and_stale_confirmation_is_not_success(strategy, window):
    async with laboratory(strategy, window) as lab:
        device = lab.devices["desk"]
        device.write_gate, device.confirm_gate = asyncio.Event(), asyncio.Event()
        command = lab.submit(["desk"], "on")
        async with asyncio.timeout(3):
            try:
                await device.write_entered.wait()
                device.stale_reads = 1
                device.write_gate.set()
                await device.confirm_entered.wait()
                independent = lab.submit(["porch"], "on")
                assert (await lab.wait(independent["id"]))["status"] == "completed"
                assert not lab._done[command["id"]].done()
            finally:
                device.write_gate.set()
                device.confirm_gate.set()
            result = await lab.wait(command["id"])
        assert result["status"] == "failed"
        assert device.physical is True
        assert lab.manager.get_state("desk").on is False


async def test_desired_adopts_idle_external_state_but_preserves_failed_intent():
    async with laboratory("desired") as lab:
        device = lab.devices["desk"]
        device.external_change(True)
        await lab.observe()
        assert lab.desired["desk"] is True
        device.fail_writes = 1
        assert (await lab.wait(lab.submit(["desk"], "off")["id"]))["status"] == "failed"
        await lab.observe()
        assert lab.desired["desk"] is False and lab.manager.get_state("desk").on is True
        receipts = lab.reconcile()
        await asyncio.gather(*(lab.wait(receipt["id"]) for receipt in receipts))
        assert device.physical is False
        assert not lab.needs_reconcile


@pytest.mark.parametrize("strategy,window", VARIANTS)
async def test_http_acceptance_does_not_wait_for_device_io(strategy, window):
    async with laboratory(strategy, window) as lab:
        application = FastAPI()
        application.state.experiments = ExperimentSession()
        application.state.experiments.lab = lab
        application.include_router(router)
        device = lab.devices["desk"]
        device.write_gate = asyncio.Event()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(application), base_url="http://bean"
        ) as client:
            try:
                first = await client.post(
                    "/api/experiments/commands",
                    json={"device_ids": ["desk"], "action": "on"},
                )
                assert first.status_code == 202
                await asyncio.wait_for(device.write_entered.wait(), 1)
                second = await asyncio.wait_for(
                    client.post(
                        "/api/experiments/commands",
                        json={"device_ids": ["desk"], "action": "toggle"},
                    ),
                    1,
                )
                assert second.status_code == 202
                assert not lab._done[first.json()["id"]].done()
            finally:
                device.write_gate.set()


async def test_coalescing_overlapping_groups_applies_all_logical_transitions():
    async with laboratory("coalesce") as lab:
        records = [
            lab.submit(["desk", "bedside"], "on", room_toggle=True),
            lab.submit(["desk"], "off"),
            lab.submit(["desk", "bedside"], "toggle", room_toggle=True),
        ]
        completed = await asyncio.gather(
            *(lab.wait(record["id"]) for record in records)
        )
        assert [record["logical_after"] for record in completed] == [
            {"bedside": True, "desk": True},
            {"desk": False},
            {"bedside": True, "desk": True},
        ]
        assert (
            lab.devices["desk"].applied_writes
            == lab.devices["bedside"].applied_writes
            == 1
        )


@pytest.mark.parametrize("strategy,window", VARIANTS)
async def test_lost_acknowledgement_never_replays_toggle(strategy, window):
    async with laboratory(strategy, window) as lab:
        device = lab.devices["desk"]
        device.fail_after_write = 1
        result = await lab.wait(lab.submit(["desk"], "toggle")["id"])
        assert result["status"] == "failed"
        assert device.physical is True
        assert device.write_attempts == 1
        assert "desk" in lab.needs_reconcile
        # A later user toggle is a new operation, not a replay of the first one.
        result = await lab.wait(lab.submit(["desk"], "toggle")["id"])
        assert result["status"] == "completed"
        assert device.physical is False and device.write_attempts == 2


async def test_reset_cannot_replace_a_device_during_observation():
    async with laboratory("fresh") as lab:
        session = ExperimentSession()
        session.lab = lab
        lab.devices["desk"].read_gate = asyncio.Event()
        observation = asyncio.create_task(lab.observe())
        try:
            await lab.devices["desk"].read_entered.wait()
            with pytest.raises(HTTPException) as error:
                await session.reset("desired", 0)
            assert error.value.status_code == 409
            assert session.lab is lab
        finally:
            lab.devices["desk"].read_gate.set()
            await observation


async def test_invalid_settings_do_not_partially_change_device():
    async with laboratory("fresh") as lab:
        application = FastAPI()
        application.state.experiments = ExperimentSession()
        application.state.experiments.lab = lab
        application.include_router(router)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(application), base_url="http://bean"
        ) as client:
            response = await client.patch(
                "/api/experiments/devices/desk", json={"online": False, "read_ms": None}
            )
        assert response.status_code == 422
        assert lab.devices["desk"].online


@pytest.mark.parametrize("strategy,window", VARIANTS)
async def test_external_change_during_confirmation_is_outside_the_lock_guarantee(
    strategy, window
):
    async with laboratory(strategy, window) as lab:
        device = lab.devices["desk"]
        device.confirm_gate = asyncio.Event()
        command = lab.submit(["desk"], "on")
        try:
            await asyncio.wait_for(device.confirm_entered.wait(), 2)
            # Observation already captured ON; a physical switch bypasses Bean.
            device.external_change(False)
        finally:
            device.confirm_gate.set()
        result = await lab.wait(command["id"])
        assert result["status"] == "completed"
        assert lab.manager.get_state("desk").on is True
        assert device.physical is False
        # No strategy can turn a sampled observation into a permanent guarantee.
        await lab.observe()
        assert lab.manager.get_state("desk").on is False
