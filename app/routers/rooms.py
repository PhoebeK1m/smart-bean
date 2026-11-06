from fastapi import APIRouter, HTTPException, Request

from app.schemas import DeviceState

router = APIRouter(prefix="/api/rooms", tags=["rooms"])


@router.post("/{room}/{action}", response_model=list[DeviceState])
async def command_room(room: str, action: str, request: Request):
    if action not in ("on", "off", "toggle"):
        raise HTTPException(status_code=404, detail="not found")
    manager = request.app.state.device_manager
    try:
        return await manager.command_room(room, action)
    except KeyError:
        raise HTTPException(status_code=404, detail="no devices in that room")
