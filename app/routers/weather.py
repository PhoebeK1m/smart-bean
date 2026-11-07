from fastapi import APIRouter, Request

from app.schemas import WeatherResponse, ForecastResponse

router = APIRouter(prefix="/api/weather", tags=["weather"])


@router.get("", response_model=WeatherResponse)
async def get_weather(request: Request):
    return await request.app.state.weather_client.get()


@router.get("/forecast", response_model=ForecastResponse)
async def get_forecast(request: Request):
    return await request.app.state.weather_client.get_forecast()
