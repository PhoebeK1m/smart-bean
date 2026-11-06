from fastapi import APIRouter, Request

from app.schemas import WeatherResponse

router = APIRouter(prefix="/api/weather", tags=["weather"])


@router.get("", response_model=WeatherResponse)
async def get_weather(request: Request):
    return await request.app.state.weather_client.get()
