"""Manually specified outcomes, written before the live-demo implementation."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from app.assistant.service import AssistantService
from app.config import Settings
from app.devices.manager import DeviceManager

CASES = json.loads(
    (Path(__file__).parent / "fixtures/assistant_demo_commands.json").read_text()
)


@pytest.mark.parametrize(
    "actions,expected",
    [
        (("on", "off"), False),
        (("off", "on"), True),
        (("on", "toggle"), False),
        (("toggle", "on"), True),
    ],
)
async def test_competing_room_commands_follow_acceptance_order(
    demo_client, actions, expected
):
    client, manager = demo_client
    entered, release = asyncio.Event(), asyncio.Event()
    device = manager._devices["desk"]
    original_on, original_off = device.turn_on, device.turn_off

    async def blocked_on():
        entered.set()
        await release.wait()
        return await original_on()

    async def blocked_off():
        entered.set()
        await release.wait()
        return await original_off()

    device.turn_on, device.turn_off = blocked_on, blocked_off
    async with asyncio.timeout(3):
        try:
            first = (
                await client.post(
                    "/api/commands", json={"room": "Bedroom", "action": actions[0]}
                )
            ).json()
            await entered.wait()
            second = (
                await client.post(
                    "/api/commands", json={"room": "Bedroom", "action": actions[1]}
                )
            ).json()
            assert first["sequence"] < second["sequence"]
            assert manager.scheduler.get(first["id"]).status == "running"
            assert manager.scheduler.get(second["id"]).status == "queued"
        finally:
            release.set()
            await asyncio.gather(
                *(handle.wait() for handle in list(manager.scheduler._active.values()))
            )
    assert manager.get_state("desk").on is expected
    assert manager.get_state("bedside").on is expected
    assert manager.get_state("porch").on is False
    assert (
        manager.scheduler.get(first["id"]).finished_at
        <= manager.scheduler.get(second["id"]).started_at
    )


@pytest.mark.parametrize("case", CASES, ids=[case["message"] for case in CASES])
async def test_labeled_commands(case):
    manager = DeviceManager(
        [
            {
                "id": id,
                "name": id.title(),
                "room": "Outside" if id == "porch" else "Bedroom",
                "type": "mock",
                "category": "light",
                "initial_on": on,
                "simulate_offline": id in case.get("offline", []),
            }
            for id, on in case["initial"].items()
        ]
    )
    await manager.refresh_all()
    for device in manager._devices.values():
        device.turn_on = AsyncMock(wraps=device.turn_on)
        device.turn_off = AsyncMock(wraps=device.turn_off)
    service = AssistantService(
        manager, SimpleNamespace(), SimpleNamespace(), Settings(_env_file=None)
    )
    response = await service.respond(case["message"])
    assert response.status == case["status"]
    assert {id: device._on for id, device in manager._devices.items()} == case[
        "expected"
    ]
    assert (
        sorted(
            id
            for id, device in manager._devices.items()
            if device.turn_on.await_count + device.turn_off.await_count
        )
        == case["written"]
    )
    for device in manager._devices.values():
        assert device.turn_on.await_count + device.turn_off.await_count <= 1
    if "reported" in case:
        assert [device["id"] for device in response.data["devices"]] == case["reported"]


@pytest.fixture
async def demo_client(monkeypatch):
    from evaluation.demo import app

    monkeypatch.setenv("BEAN_VOICE_ENABLED", "false")
    monkeypatch.setenv("BEAN_DEMO_LIVE_CALENDAR", "false")
    monkeypatch.setenv("BEAN_DEMO_LIVE_WEATHER", "false")
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://bean"
        ) as client:
            yield client, app.state.device_manager


async def test_demo_defaults_to_text_with_shared_fixture(demo_client):
    client, _ = demo_client
    status = (await client.get("/api/assistant/v1/status")).json()
    assert status["enabled"] and status["mode"] == "text"
    assert not status["voice"]["enabled"]
    assert (
        await client.post("/api/assistant/v1/transcribe", content=b"unused")
    ).status_code == 404
    states = (await client.get("/api/devices")).json()
    assert [(state["id"], state["room"]) for state in states] == [
        ("desk", "Bedroom"),
        ("bedside", "Bedroom"),
        ("porch", "Outside"),
        ("bedroom_ceiling", "Bedroom"),
        ("living_ceiling", "Living Room"),
        ("kitchen_ceiling", "Kitchen"),
    ]
    assert all(state["online"] and state["on"] is False for state in states)


async def test_offline_demo_calendar_routes_stay_disconnected(demo_client):
    client, _ = demo_client
    assert (await client.get("/api/calendar/next")).json()["configured"] is False
    assert (await client.get("/api/calendar/reminders")).json()["configured"] is False
    assert (await client.get("/api/calendar/upcoming")).json() == []
    assert (await client.get("/api/calendar/calendars")).json() == []
    assert (await client.post("/api/calendar/calendars", json=[])).status_code == 503


async def test_offline_demo_weather_routes_stay_unavailable(demo_client):
    client, _ = demo_client
    for path in ("/api/weather", "/api/weather/forecast"):
        response = await client.get(path)
        assert response.status_code == 200
        assert response.json()["available"] is False


@pytest.mark.parametrize("live_calendar", [False, True])
async def test_demo_austin_weather_shared_by_dashboard_and_assistant(
    monkeypatch, tmp_path, live_calendar
):
    from app.schemas import ForecastResponse, WeatherResponse
    from evaluation import demo

    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text(
        "BEAN_LOCATION=Elsewhere\nBEAN_LATITUDE=1\nBEAN_LONGITUDE=2\n"
        "BEAN_TIMEZONE=UTC\nBEAN_UNITS=fahrenheit\nBEAN_WEATHER_CACHE_MINUTES=10\n"
    )
    for name in ("BEAN_UNITS", "BEAN_WEATHER_CACHE_MINUTES"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("BEAN_DEMO_LIVE_WEATHER", "true")
    monkeypatch.setenv("BEAN_DEMO_LIVE_CALENDAR", str(live_calendar).lower())
    monkeypatch.setenv("BEAN_VOICE_ENABLED", "false")
    current = WeatherResponse(
        available=True, temperature=72, unit="F", condition="Clear", high=78, low=55
    )
    weather_client = SimpleNamespace(
        get=AsyncMock(return_value=current),
        get_forecast=AsyncMock(return_value=ForecastResponse(available=False)),
    )
    factory = Mock(return_value=weather_client)
    monkeypatch.setattr(demo, "WeatherClient", factory)
    async with demo.app.router.lifespan_context(demo.app):
        factory.assert_called_once_with(
            latitude=30.2672,
            longitude=-97.7431,
            timezone="America/Chicago",
            units="fahrenheit",
            cache_minutes=10,
        )
        assert demo.app.state.assistant.weather is weather_client
        assert (
            isinstance(demo.app.state.calendar_client, demo.CalendarClient)
            is live_calendar
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(demo.app), base_url="http://bean"
        ) as client:
            assert (await client.get("/api/weather")).json() == current.model_dump()
            response = await client.post(
                "/api/assistant/v1/message", json={"message": "What is the weather?"}
            )
            assert response.json()["status"] == "ok"
            assert response.json()["data"] == current.model_dump()
            forecast = await client.get("/api/weather/forecast")
            assert forecast.status_code == 200
            weather_client.get_forecast.assert_awaited_once()
            meta = (await client.get("/api/meta")).json()
            assert meta["location"] == "Austin"
            assert meta["timezone"] == "America/Chicago"


async def test_demo_live_calendar_uses_existing_settings_and_shared_client(
    monkeypatch, tmp_path
):
    from app.schemas import CalendarResponse, RemindersResponse
    from evaluation import demo

    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("BEAN_TIMEZONE=America/Chicago\n")
    monkeypatch.delenv("BEAN_TIMEZONE", raising=False)
    monkeypatch.setenv("BEAN_DEMO_LIVE_CALENDAR", "true")
    monkeypatch.setenv("BEAN_DEMO_LIVE_WEATHER", "false")
    monkeypatch.setenv("BEAN_VOICE_ENABLED", "false")
    calendar_client = SimpleNamespace(
        get_next_event=AsyncMock(
            return_value=CalendarResponse(configured=True, available=True)
        ),
        get_reminders=AsyncMock(
            return_value=RemindersResponse(configured=True, available=True, items=[])
        ),
        get_upcoming_events=AsyncMock(return_value=[]),
        list_calendars=AsyncMock(return_value=[]),
    )
    factory = Mock(return_value=calendar_client)
    monkeypatch.setattr(demo, "CalendarClient", factory)
    async with demo.app.router.lifespan_context(demo.app):
        factory.assert_called_once_with(timezone="America/Chicago")
        assert demo.app.state.assistant.calendar is calendar_client
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(demo.app), base_url="http://bean"
        ) as client:
            event = (await client.get("/api/calendar/next")).json()
            assert event["configured"] and event["available"]
            assert (await client.get("/api/calendar/reminders")).json()["configured"]
            assert (await client.get("/api/calendar/upcoming")).json() == []
            assert (await client.get("/api/calendar/calendars")).json() == []
            assert (await client.get("/api/meta")).json()[
                "timezone"
            ] == "America/Chicago"
            assert all(
                state["type"] == "mock"
                for state in (await client.get("/api/devices")).json()
            )
        calendar_client.get_next_event.assert_awaited_once()
        calendar_client.get_reminders.assert_awaited_once()
        calendar_client.get_upcoming_events.assert_awaited_once()
        calendar_client.list_calendars.assert_awaited_once()


async def test_demo_voice_transcript_controls_the_shared_home(monkeypatch):
    from app.assistant.voice import VoiceService
    from evaluation.demo import app

    monkeypatch.setenv("BEAN_VOICE_ENABLED", "true")
    monkeypatch.setenv("BEAN_DEMO_LIVE_CALENDAR", "false")
    monkeypatch.setenv("BEAN_DEMO_LIVE_WEATHER", "false")
    # Exercise demo wiring without requiring a microphone or speech models.
    transcribe = AsyncMock(return_value="Turn on Desk")
    monkeypatch.setattr(VoiceService, "transcribe", transcribe)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://bean"
        ) as client:
            status = (await client.get("/api/assistant/v1/status")).json()
            assert status["voice"]["enabled"]
            transcript = await client.post(
                "/api/assistant/v1/transcribe",
                content=b"test audio",
                headers={"Content-Type": "audio/wav"},
            )
            assert transcript.status_code == 200
            transcribe.assert_awaited_once_with(b"test audio")
            assert app.state.device_manager.scheduler.records() == []
            response = await client.post(
                "/api/assistant/v1/message",
                json={"message": transcript.json()["text"]},
            )
            assert response.json()["status"] == "ok"
            dashboard = (await client.get("/api/devices")).json()
            live = (await client.get("/api/demo/state")).json()
            assert live["devices"] == dashboard
            assert {state["id"]: state["on"] for state in dashboard} == {
                "desk": True,
                "bedside": False,
                "porch": False,
                "bedroom_ceiling": False,
                "living_ceiling": False,
                "kitchen_ceiling": False,
            }
            assert live["commands"][-1]["device_ids"] == ["desk"]
            assert live["commands"][-1]["status"] == "completed"


async def test_two_clients_share_room_order_and_real_timestamps(demo_client):
    client, manager = demo_client
    first, second = await asyncio.gather(
        client.post(
            "/api/commands",
            json={"room": "Bedroom", "action": "toggle"},
            headers={"X-Bean-Client": "Window A"},
        ),
        client.post(
            "/api/commands",
            json={"room": "Bedroom", "action": "toggle"},
            headers={"X-Bean-Client": "Window B"},
        ),
    )
    assert first.status_code == second.status_code == 202
    await asyncio.gather(
        *(handle.wait() for handle in list(manager.scheduler._active.values()))
    )
    snapshot = (await client.get("/api/demo/state")).json()
    records = snapshot["commands"]
    assert [record["source"] for record in records] == ["Window A", "Window B"]
    assert records[0]["sequence"] < records[1]["sequence"]
    assert records[0]["finished_at"] <= records[1]["started_at"]
    assert all(
        record["accepted_at"] <= record["started_at"] <= record["finished_at"]
        for record in records
    )
    assert all(not state["on"] for state in snapshot["devices"])


async def test_simulator_failure_reset_and_busy_guard(demo_client):
    client, manager = demo_client
    assert (
        await client.patch(
            "/api/demo/devices/bedside", json={"online": False, "delay_ms": 0}
        )
    ).status_code == 200
    response = await client.post(
        "/api/assistant/v1/message", json={"message": "Turn on bedroom lights"}
    )
    assert response.json()["status"] == "error"
    assert response.json()["data"]["confirmed"] == 2
    assert manager._devices["bedside"].on is False
    assert manager._devices["bedside"].writes == []
    handle = manager.submit_command(["desk"], "off")
    assert (await client.post("/api/demo/reset")).status_code == 409
    assert (
        await client.patch("/api/demo/devices/desk", json={"delay_ms": 0})
    ).status_code == 409
    await handle.wait()
    reset = await client.post("/api/demo/reset")
    assert reset.status_code == 200
    snapshot = reset.json()
    assert all(
        state["online"] and state["on"] is False for state in snapshot["devices"]
    )
    assert all(config["delay_ms"] == 200 for config in snapshot["simulation"].values())
    assert snapshot["commands"]  # Keep the evidence; reset does not erase history.


async def test_simulator_rejects_invalid_configuration_and_cross_origin(demo_client):
    client, _ = demo_client
    for payload in (
        {"delay_ms": -1},
        {"delay_ms": 10001},
        {"on": True},
        {"online": None},
    ):
        assert (
            await client.patch("/api/demo/devices/desk", json=payload)
        ).status_code == 422
    assert (
        await client.patch("/api/demo/devices/missing", json={"online": False})
    ).status_code == 404
    assert (
        await client.post("/api/demo/reset", headers={"Origin": "http://elsewhere"})
    ).status_code == 403


async def test_ambiguous_exception_never_changes_devices(demo_client):
    client, manager = demo_client
    await client.patch("/api/devices/desk", json={"name": "Lamp"})
    await client.patch("/api/devices/bedside", json={"name": "Lamp"})
    response = (
        await client.post(
            "/api/assistant/v1/message",
            json={"message": "Turn off everything except Lamp"},
        )
    ).json()
    assert response["status"] == "clarification"
    assert len(response["choices"]) == 2
    assert manager.scheduler.records() == []
    assert all(not device.writes for device in manager._devices.values())


async def test_live_history_observes_independent_execution_and_returns_copies(
    demo_client,
):
    client, manager = demo_client
    entered, release = asyncio.Event(), asyncio.Event()
    original = manager._devices["desk"].turn_on

    async def held():
        entered.set()
        await release.wait()
        return await original()

    manager._devices["desk"].turn_on = held
    first = (
        await client.post(
            "/api/commands",
            json={"device_ids": ["desk"], "action": "on"},
            headers={"X-Bean-Client": "Window A"},
        )
    ).json()
    async with asyncio.timeout(3):
        try:
            await entered.wait()
            second = (
                await client.post(
                    "/api/commands",
                    json={"device_ids": ["porch"], "action": "on"},
                    headers={"X-Bean-Client": "Window B"},
                )
            ).json()
            await manager.scheduler._active[second["id"]].wait()
            snapshot = (await client.get("/api/demo/state")).json()
            assert snapshot["commands"][0]["status"] == "running"
            assert snapshot["commands"][1]["status"] == "completed"
            copy = manager.scheduler.records()
            copy[0].status = "cancelled"
            assert manager.scheduler.get(first["id"]).status == "running"
        finally:
            release.set()
            await asyncio.gather(
                *(handle.wait() for handle in list(manager.scheduler._active.values()))
            )
    assert (
        manager.scheduler.get(second["id"]).finished_at
        < manager.scheduler.get(first["id"]).finished_at
    )


async def test_assistant_room_toggles_use_room_semantics_and_preserve_client_source(
    demo_client,
):
    client, manager = demo_client
    responses = await asyncio.gather(
        *(
            client.post(
                "/api/assistant/v1/message",
                json={"message": "Toggle bedroom lights"},
                headers={"X-Bean-Client": f"Window {label}"},
            )
            for label in ("A", "B")
        )
    )
    assert all(response.json()["status"] == "ok" for response in responses)
    assert all(not device.on for device in manager._devices.values())
    assert {record.source for record in manager.scheduler.records()} == {
        "Window A",
        "Window B",
    }
