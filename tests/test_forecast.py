import datetime as dt
from types import SimpleNamespace
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.assistant.commands import parse_message
from app.assistant.models import Command
from app.assistant.service import AssistantService
from app.config import Settings
from app.integrations.weather import WeatherClient
from app.routers.weather import router
from app.schemas import ForecastDay, ForecastResponse


@pytest.mark.parametrize(
    "text,period",
    [
        ("Weather tomorrow", "tomorrow"),
        ("What's tomorrow's weather?", "tomorrow"),
        ("What will the weather be like tomorrow?", "tomorrow"),
        ("Forecast for the whole week", "week"),
        ("What's the weather this week?", "week"),
        ("Forecast next seven days", "week"),
    ],
)
def test_forecast_commands(text, period):
    command = parse_message(text)
    assert command.tool == "weather"
    assert command.period == period


def client_and_data():
    client = WeatherClient(30, -97, "America/Chicago", "fahrenheit", 10)
    today = dt.datetime.now(ZoneInfo("America/Chicago")).date()
    daily = {
        "time": [(today + dt.timedelta(days=i)).isoformat() for i in range(7)],
        "weather_code": [0, 61, 3, 0, 1, 2, 0],
        "temperature_2m_max": [75] * 7,
        "temperature_2m_min": [50] * 7,
        "precipitation_probability_max": [10] * 7,
    }
    return client, daily


def mock_api(monkeypatch, daily):
    calls = []
    original = httpx.AsyncClient

    def handle(request):
        calls.append(request)
        return httpx.Response(200, json={"daily": daily})

    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: original(transport=httpx.MockTransport(handle), **kwargs),
    )
    return calls


async def test_forecast_fetch_cache_and_units(monkeypatch):
    client, daily = client_and_data()
    calls = mock_api(monkeypatch, daily)
    result = await client.get_forecast()
    assert result.available and result.unit == "F"
    assert len(result.days) == 7 and result.days[1].condition == "Rain"
    assert (await client.get_forecast()) is result
    assert len(calls) == 1
    assert calls[0].url.params["forecast_days"] == "7"
    assert calls[0].url.params["timezone"] == "America/Chicago"


@pytest.mark.parametrize("fault", ["missing", "null", "old", "short"])
async def test_forecast_fails_closed(monkeypatch, fault):
    client, daily = client_and_data()
    mock_api(monkeypatch, daily)
    assert (await client.get_forecast()).available
    client._forecast_at = 0
    if fault == "missing":
        del daily["weather_code"]
    if fault == "null":
        daily["temperature_2m_max"][1] = None
    if fault == "old":
        daily["time"][0] = "2000-01-01"
    if fault == "short":
        daily["precipitation_probability_max"] = [5]
    result = await client.get_forecast()
    assert not result.available and not result.days


async def test_assistant_selects_local_tomorrow_and_week():
    today = dt.date(2026, 11, 6)
    days = [
        ForecastDay(
            date=(today + dt.timedelta(days=i)).isoformat(),
            condition="Clear",
            high=70 + i,
            low=40,
            rain_chance=0,
        )
        for i in range(7)
    ]
    weather = SimpleNamespace(
        get_forecast=AsyncMock(
            return_value=ForecastResponse(available=True, unit="F", days=days)
        )
    )
    service = AssistantService(
        None, weather, None, Settings(_env_file=None, bean_timezone="America/Chicago")
    )
    service.now = lambda: dt.datetime(
        2026, 11, 6, 23, tzinfo=ZoneInfo("America/Chicago")
    )
    tomorrow = await service.respond("weather tomorrow")
    assert tomorrow.data["days"] == [days[1].model_dump()]
    assert tomorrow.text == "Tomorrow: Clear, high 71°F, low 40°F, precipitation 0%."
    week = await service.respond("weather this week")
    assert len(week.data["days"]) == 7
    assert "starting today" in week.text
    assert len(week.text.splitlines()) == 8
    assert (
        week.text.splitlines()[1] == "Fri: Clear, high 70°, low 40°, precipitation 0%."
    )
    weather.get_forecast.return_value = ForecastResponse(
        available=True, unit="F", days=days[:1]
    )
    assert (await service.respond("weather tomorrow")).status == "error"
    with pytest.raises(ValueError):
        Command(tool="schedule", period="week")


def test_additive_forecast_route():
    app = FastAPI()
    app.include_router(router)
    app.state.weather_client = SimpleNamespace(
        get_forecast=AsyncMock(return_value=ForecastResponse(available=False))
    )
    assert TestClient(app).get("/api/weather/forecast").json()["available"] is False
