import httpx
import pytest

from app.integrations.weather import WeatherClient, condition_for_code


def test_condition_for_code_known_and_unknown():
    assert condition_for_code(0) == "Clear"
    assert condition_for_code(61) == "Rain"
    assert condition_for_code(9999) == "Unknown"


@pytest.mark.network
async def test_weather_client_live_fetch_austin():
    # Exercises the real Open-Meteo integration end-to-end (network required).
    client = WeatherClient(
        latitude=30.2672, longitude=-97.7431, timezone="America/Chicago",
        units="fahrenheit", cache_minutes=10,
    )
    result = await client.get()
    assert result.available is True
    assert result.unit == "F"
    assert isinstance(result.temperature, (int, float))
    assert isinstance(result.condition, str) and result.condition != "Unknown"
    assert isinstance(result.is_day, bool)


@pytest.mark.network
async def test_weather_client_caches_within_ttl(monkeypatch):
    client = WeatherClient(
        latitude=30.2672, longitude=-97.7431, timezone="America/Chicago",
        units="fahrenheit", cache_minutes=10,
    )
    call_count = 0
    real_client_cls = httpx.AsyncClient

    class CountingClient(real_client_cls):
        async def get(self, *args, **kwargs):
            nonlocal call_count
            call_count += 1
            return await super().get(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", CountingClient)

    await client.get()
    await client.get()
    assert call_count == 1  # second call served from cache, no new request


async def test_weather_client_fails_closed_on_error(monkeypatch):
    client = WeatherClient(
        latitude=30.2672, longitude=-97.7431, timezone="America/Chicago",
        units="fahrenheit", cache_minutes=10,
    )

    class BrokenClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, *args, **kwargs):
            raise httpx.ConnectError("offline", request=httpx.Request("GET", "https://example.com"))

    monkeypatch.setattr(httpx, "AsyncClient", BrokenClient)

    result = await client.get()
    assert result.available is False
    assert result.temperature is None
