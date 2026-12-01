"""Offline dashboard: uv run uvicorn evaluation.demo:app --port 8001."""

from contextlib import AsyncExitStack, asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from fastapi import FastAPI, HTTPException, Request
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.assistant.service import AssistantService
from app.assistant.voice import VoiceService
from app.config import Settings
from app.devices.manager import DeviceManager, load_device_configs
from app.devices.scheduler import command_source
from app.integrations.calendar import CalendarClient
from app.integrations.weather import WeatherClient
from app.routers import (
    assistant,
    calendar,
    commands,
    device_setup,
    devices,
    rooms,
    wake,
    weather,
)
from app.schemas import (
    CalendarResponse,
    ForecastResponse,
    RemindersResponse,
    ScheduleResponse,
    WeatherResponse,
)
from evaluation.experiment_api import ExperimentSession
from evaluation.experiment_api import router as experiment_router
from evaluation.simulated import SimulatedDevice

ROOT = Path(__file__).resolve().parents[1]


class DemoSettings(Settings):
    bean_demo_live_calendar: bool = False
    bean_demo_live_weather: bool = False


class OfflineWeather:
    async def get(self):
        return WeatherResponse(available=False)

    async def get_forecast(self):
        return ForecastResponse(available=False)


class OfflineCalendar:
    async def get_next_event(self, **kwargs):
        return CalendarResponse(configured=False, available=False)

    async def get_events_between(self, *args, **kwargs):
        return ScheduleResponse(configured=False, available=False)

    async def get_reminders(self):
        return RemindersResponse(configured=False, available=False, items=[])

    async def get_upcoming_events(self):
        return []

    async def list_calendars(self):
        return []

    def _disabled(self, *args):
        raise HTTPException(503, "Enable BEAN_DEMO_LIVE_CALENDAR to use your calendar.")

    set_calendar_prefs = _disabled
    set_event_priority = _disabled
    set_checked = _disabled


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

    def require_idle(self, ids):
        if any(
            set(record.device_ids) & set(ids) for record in self.scheduler.records(0)
        ):
            raise HTTPException(
                409,
                "Wait for accepted commands to finish before changing the simulator.",
            )

    async def configure_simulation(self, device_id, changes):
        if device_id not in self._devices:
            raise HTTPException(404, "Simulated device not found")
        self.require_idle([device_id])
        device, lock = self._devices[device_id], self._locks[device_id]
        async with lock:
            self.require_idle([device_id])
            if self._devices.get(device_id) is not device:
                raise HTTPException(409, "Device changed; reload the simulator.")
            if "online" in changes:
                device.online = changes["online"]
            if "delay_ms" in changes:
                device.write_delay = changes["delay_ms"] / 1000
            self._publish(device, device.snapshot())

    async def reset_simulation(self):
        targets = {
            id: (device, self._locks[id])
            for id, device in sorted(self._devices.items())
        }
        self.require_idle(targets)
        async with AsyncExitStack() as stack:
            for _, lock in targets.values():
                await stack.enter_async_context(lock)
            self.require_idle(targets)
            if set(targets) != set(self._devices) or any(
                self._devices[id] is not device for id, (device, _) in targets.items()
            ):
                raise HTTPException(409, "Devices changed; try resetting again.")
            for device, _ in targets.values():
                device.on, device.online, device.write_delay = False, True, 0.2
                self._publish(device, device.snapshot())


@asynccontextmanager
async def lifespan(app):
    # All CRUD writes stay in a temporary directory, never household config.
    with TemporaryDirectory(prefix="bean-demo-") as directory:
        configs = load_device_configs(ROOT / "config" / "devices.demo.json")
        manager = DemoManager(configs, config_path=Path(directory) / "devices.json")
        app.state.device_manager = manager
        app.state.demo_started_at = monotonic()
        app.state.discovery_catalog_path = None
        # Offline runs ignore household settings; live integrations are opt-in.
        settings = DemoSettings(_env_file=None)
        if settings.bean_demo_live_calendar or settings.bean_demo_live_weather:
            settings = DemoSettings()
        else:
            settings.bean_timezone, settings.bean_location = "UTC", "Simulation"
        if settings.bean_demo_live_weather:
            settings.bean_location = "Austin"
            settings.bean_latitude, settings.bean_longitude = 30.2672, -97.7431
            settings.bean_timezone = "America/Chicago"
        app.state.demo_settings = settings
        app.state.calendar_client = (
            CalendarClient(timezone=settings.bean_timezone)
            if settings.bean_demo_live_calendar
            else OfflineCalendar()
        )
        app.state.weather_client = (
            WeatherClient(
                latitude=settings.bean_latitude,
                longitude=settings.bean_longitude,
                timezone=settings.bean_timezone,
                units=settings.bean_units,
                cache_minutes=settings.bean_weather_cache_minutes,
            )
            if settings.bean_demo_live_weather
            else OfflineWeather()
        )
        app.state.voice = (
            VoiceService(settings) if settings.bean_voice_enabled else None
        )
        app.state.assistant = AssistantService(
            manager,
            app.state.weather_client,
            app.state.calendar_client,
            settings,
        )
        await manager.start_polling(2)
        app.state.experiments = ExperimentSession()
        await app.state.experiments.reset("baseline", 0)
        try:
            yield
        finally:
            await app.state.experiments.lab.close()
            await manager.stop_polling()


app = FastAPI(title="Bean — offline concurrency demo", lifespan=lifespan)


@app.middleware("http")
async def demo_client_source(request, call_next):
    label = request.headers.get("X-Bean-Client", "API / dashboard")
    # A presentation label, not an authenticated user identity.
    if label not in {"Window A", "Window B", "API / dashboard"}:
        label = "API / dashboard"
    token = command_source.set(label)
    try:
        response = await call_next(request)
        if request.url.path.startswith(("/api/demo/", "/api/experiments/")):
            response.headers["Cache-Control"] = "no-store"
        return response
    finally:
        command_source.reset(token)


class SimulationSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    online: bool | None = None
    delay_ms: int | None = Field(default=None, ge=0, le=10000)

    @model_validator(mode="after")
    def non_null_settings(self):
        if not self.model_fields_set or any(
            getattr(self, name) is None for name in self.model_fields_set
        ):
            raise ValueError("Supply an online flag or a delay in milliseconds")
        return self


@app.get("/api/demo/state")
async def demo_state(request: Request):
    manager = request.app.state.device_manager
    return {
        "started_at": request.app.state.demo_started_at,
        "now": monotonic(),
        "devices": manager.list_states(),
        "simulation": {
            id: {"online": device.online, "delay_ms": round(device.write_delay * 1000)}
            for id, device in manager._devices.items()
        },
        "commands": manager.scheduler.records(),
    }


@app.patch("/api/demo/devices/{device_id}")
async def configure_simulation(
    device_id: str, payload: SimulationSettings, request: Request
):
    assistant.require_same_origin(request)
    await request.app.state.device_manager.configure_simulation(
        device_id, payload.model_dump(exclude_unset=True)
    )
    return await demo_state(request)


@app.post("/api/demo/reset")
async def reset_simulation(request: Request):
    assistant.require_same_origin(request)
    await request.app.state.device_manager.reset_simulation()
    return await demo_state(request)


for router in (
    experiment_router,
    devices.router,
    device_setup.router,
    rooms.router,
    commands.router,
    assistant.router,
    wake.router,
    calendar.router,
    weather.router,
):
    app.include_router(router)


@app.get("/api/meta")
async def meta(request: Request):
    settings = request.app.state.demo_settings
    return {
        "timezone": settings.bean_timezone,
        "units": settings.bean_units,
        "location": settings.bean_location,
        "now_iso": datetime.now(UTC).isoformat(),
        "device_poll_ms": 1000,
    }


app.mount("/public", StaticFiles(directory=ROOT / "public"), name="public")
app.mount("/", StaticFiles(directory=ROOT / "app" / "static", html=True), name="static")
