"""Offline dashboard: uv run uvicorn evaluation.demo:app --port 8001."""

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.assistant.service import AssistantService
from app.config import Settings
from app.devices.manager import DeviceManager
from app.routers import assistant, commands, device_setup, devices, rooms
from app.schemas import CalendarResponse, ScheduleResponse, WeatherResponse
from evaluation.simulated import SimulatedDevice

ROOT = Path(__file__).resolve().parents[1]


class OfflineWeather:
    async def get(self):
        return WeatherResponse(available=False)


class OfflineCalendar:
    async def get_next_event(self, **kwargs):
        return CalendarResponse(configured=False, available=False)

    async def get_events_between(self, *args, **kwargs):
        return ScheduleResponse(configured=False, available=False)


class DemoManager(DeviceManager):
    def _make_device(self, entry, *, register=True):
        if entry.get("type") != "mock":
            raise ValueError("The offline demo accepts simulated devices only")
        device = SimulatedDevice(
            entry["id"],
            entry.get("room"),
            entry.get("initial_on", False),
            write_delay=0.2,
        )
        device.name = entry["name"]
        return device


@asynccontextmanager
async def lifespan(app):
    # All CRUD writes stay in a temporary directory, never household config.
    with TemporaryDirectory(prefix="bean-demo-") as directory:
        configs = [
            {"id": "desk", "name": "Desk", "type": "mock", "room": "Bedroom"},
            {"id": "bedside", "name": "Bedside", "type": "mock", "room": "Bedroom"},
            {"id": "porch", "name": "Porch", "type": "mock", "room": "Outside"},
        ]
        manager = DemoManager(configs, config_path=Path(directory) / "devices.json")
        app.state.device_manager = manager
        app.state.discovery_catalog_path = None
        app.state.voice = None
        app.state.assistant = AssistantService(
            manager,
            OfflineWeather(),
            OfflineCalendar(),
            Settings(_env_file=None, bean_timezone="UTC", bean_location="Simulation"),
        )
        await manager.start_polling(2)
        try:
            yield
        finally:
            await manager.stop_polling()


app = FastAPI(title="Bean — offline concurrency demo", lifespan=lifespan)
for router in (
    devices.router,
    device_setup.router,
    rooms.router,
    commands.router,
    assistant.router,
):
    app.include_router(router)


@app.get("/api/meta")
async def meta():
    return {
        "timezone": "UTC",
        "units": "fahrenheit",
        "location": "Simulation",
        "now_iso": datetime.now(UTC).isoformat(),
    }


@app.get("/api/weather")
async def weather():
    return {"available": False}


@app.get("/api/calendar/next")
async def calendar():
    return {"configured": False, "available": False, "event": None}


@app.get("/api/calendar/reminders")
@app.get("/api/calendar/upcoming")
async def events():
    return {"configured": False, "available": False, "events": [], "reminders": []}


app.mount("/public", StaticFiles(directory=ROOT / "public"), name="public")
app.mount("/", StaticFiles(directory=ROOT / "app" / "static", html=True), name="static")
