import datetime as dt

from fastapi import APIRouter, Request
from zoneinfo import ZoneInfo

from app.config import settings
from app.schemas import MetaResponse, StatusResponse

router = APIRouter(prefix="/api", tags=["meta"])


@router.get("/meta", response_model=MetaResponse)
async def get_meta():
    now = dt.datetime.now(ZoneInfo(settings.bean_timezone))
    return MetaResponse(
        location=settings.bean_location,
        timezone=settings.bean_timezone,
        units=settings.bean_units,
        now_iso=now.isoformat(),
    )


@router.get("/status", response_model=StatusResponse)
async def get_status(request: Request):
    manager = request.app.state.device_manager
    device_states = manager.list_states()
    if not device_states:
        devices_status = "no_devices"
    elif all(d.online for d in device_states):
        devices_status = "ok"
    else:
        devices_status = "degraded"

    weather = await request.app.state.weather_client.get()
    weather_status = "ok" if weather.available else "unavailable"

    calendar = await request.app.state.calendar_client.get_next_event()
    if not calendar.configured:
        calendar_status = "not_configured"
    else:
        calendar_status = "ok" if calendar.available else "unavailable"

    return StatusResponse(
        time="ok",
        devices=devices_status,
        weather=weather_status,
        calendar=calendar_status,
    )
