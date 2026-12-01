import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.config import settings
from app.devices.manager import DeviceManager
from app.devices.setup_service import DeviceSetupService
from app.integrations.calendar import CalendarClient
from app.integrations.weather import WeatherClient
from app.routers import (
    assistant,
    calendar,
    commands,
    device_setup,
    devices,
    meta,
    rooms,
    wake,
    weather,
)

logging.basicConfig(level=logging.INFO)

STATIC_DIR = Path(__file__).resolve().parent / "static"
PUBLIC_DIR = Path(__file__).resolve().parent.parent / "public"


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.device_manager = DeviceManager()
    app.state.device_setup = DeviceSetupService(app.state.device_manager)
    app.state.weather_client = WeatherClient(
        latitude=settings.bean_latitude,
        longitude=settings.bean_longitude,
        timezone=settings.bean_timezone,
        units=settings.bean_units,
        cache_minutes=settings.bean_weather_cache_minutes,
    )
    app.state.calendar_client = CalendarClient(timezone=settings.bean_timezone)
    app.state.assistant = None
    app.state.voice = None
    if settings.bean_assistant_enabled:
        try:
            from app.assistant.service import AssistantService

            app.state.assistant = AssistantService(
                app.state.device_manager,
                app.state.weather_client,
                app.state.calendar_client,
                settings,
            )
            from app.assistant.voice import VoiceService

            app.state.voice = VoiceService(settings)
        except Exception:
            logging.getLogger("bean.assistant").warning(
                "Text assistant unavailable; dashboard remains enabled"
            )

    await app.state.device_manager.start_polling(settings.bean_device_poll_interval)
    try:
        yield
    finally:
        await app.state.device_setup.close()
        await app.state.device_manager.stop_polling()


app = FastAPI(title="Bean", lifespan=lifespan)

app.include_router(devices.router)
app.include_router(device_setup.router)
app.include_router(commands.router)
app.include_router(rooms.router)
app.include_router(assistant.router)
app.include_router(wake.router)
app.include_router(weather.router)
app.include_router(calendar.router)
app.include_router(meta.router)

app.mount("/public", StaticFiles(directory=PUBLIC_DIR), name="public")
app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
