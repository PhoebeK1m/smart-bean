import logging
import time
import datetime as dt
from zoneinfo import ZoneInfo
import asyncio

import httpx

from app.schemas import WeatherResponse, ForecastDay, ForecastResponse

logger = logging.getLogger("bean.integrations.weather")

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"

# WMO weather interpretation codes -> short condition word.
_WMO_CONDITIONS = {
    0: "Clear",
    1: "Mostly Clear",
    2: "Partly Cloudy",
    3: "Cloudy",
    45: "Fog",
    48: "Fog",
    51: "Drizzle",
    53: "Drizzle",
    55: "Drizzle",
    56: "Drizzle",
    57: "Drizzle",
    61: "Rain",
    63: "Rain",
    65: "Rain",
    66: "Rain",
    67: "Rain",
    71: "Snow",
    73: "Snow",
    75: "Snow",
    77: "Snow",
    80: "Showers",
    81: "Showers",
    82: "Showers",
    85: "Snow Showers",
    86: "Snow Showers",
    95: "Thunderstorm",
    96: "Thunderstorm",
    99: "Thunderstorm",
}


def condition_for_code(code: int) -> str:
    return _WMO_CONDITIONS.get(code, "Unknown")


class WeatherClient:
    """Fetches and caches weather from Open-Meteo. Fails closed: a bad refresh
    never serves stale data, it just reports unavailable (per spec)."""

    def __init__(
        self,
        latitude: float,
        longitude: float,
        timezone: str,
        units: str,
        cache_minutes: int,
    ):
        self._latitude = latitude
        self._longitude = longitude
        self._timezone = timezone
        self._unit = "fahrenheit" if units == "fahrenheit" else "celsius"
        self._cache_seconds = cache_minutes * 60
        self._cached: WeatherResponse | None = None
        self._cached_at: float = 0.0
        self._forecast: ForecastResponse | None = None
        self._forecast_at = 0.0
        self._forecast_lock = asyncio.Lock()

    async def get_forecast(self) -> ForecastResponse:
        """Seven local dates starting today; never substitute stale or partial data."""
        async with self._forecast_lock:
            today = dt.datetime.now(ZoneInfo(self._timezone)).date()
            if (
                self._forecast
                and self._forecast.days
                and self._forecast.days[0].date == today.isoformat()
                and time.monotonic() - self._forecast_at < self._cache_seconds
            ):
                return self._forecast
            try:
                async with httpx.AsyncClient(timeout=5.0) as client:
                    response = await client.get(
                        OPEN_METEO_URL,
                        params={
                            "latitude": self._latitude,
                            "longitude": self._longitude,
                            "timezone": self._timezone,
                            "temperature_unit": self._unit,
                            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
                            "forecast_days": 7,
                        },
                    )
                    response.raise_for_status()
                    daily = response.json()["daily"]
                dates = [(today + dt.timedelta(days=i)).isoformat() for i in range(7)]
                if daily["time"] != dates:
                    raise ValueError("Incomplete or outdated forecast")
                days = [
                    ForecastDay(
                        date=date,
                        condition=condition_for_code(daily["weather_code"][i]),
                        high=round(daily["temperature_2m_max"][i]),
                        low=round(daily["temperature_2m_min"][i]),
                        rain_chance=daily["precipitation_probability_max"][i],
                    )
                    for i, date in enumerate(dates)
                ]
                self._forecast = ForecastResponse(
                    available=True,
                    unit="F" if self._unit == "fahrenheit" else "C",
                    days=days,
                )
                self._forecast_at = time.monotonic()
                return self._forecast
            except Exception:
                logger.warning("forecast refresh unavailable")
                return ForecastResponse(available=False)

    async def get(self) -> WeatherResponse:
        now = time.monotonic()
        if self._cached is not None and (now - self._cached_at) < self._cache_seconds:
            return self._cached

        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get(
                    OPEN_METEO_URL,
                    params={
                        "latitude": self._latitude,
                        "longitude": self._longitude,
                        "timezone": self._timezone,
                        "temperature_unit": self._unit,
                        "current": "temperature_2m,weather_code,is_day",
                        "daily": "temperature_2m_max,temperature_2m_min",
                        "forecast_days": 1,
                    },
                )
                resp.raise_for_status()
                data = resp.json()

            current = data["current"]
            daily = data["daily"]
            result = WeatherResponse(
                available=True,
                temperature=round(current["temperature_2m"]),
                unit="F" if self._unit == "fahrenheit" else "C",
                condition=condition_for_code(current["weather_code"]),
                is_day=current.get("is_day"),
                high=round(daily["temperature_2m_max"][0]),
                low=round(daily["temperature_2m_min"][0]),
            )
            self._cached = result
            self._cached_at = now
            return result
        except Exception:
            logger.warning("weather refresh failed", exc_info=True)
            return WeatherResponse(available=False)
