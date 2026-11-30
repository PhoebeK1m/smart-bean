from fastapi import APIRouter, HTTPException, Request, Response

from app.routers.commands import accept_command
from app.schemas import DeviceState

router = APIRouter(prefix="/api/rooms", tags=["rooms"])


@router.post("/{room}/{action}", response_model=list[DeviceState])
async def command_room(room: str, action: str, request: Request, response: Response):
    if action not in ("on", "off", "toggle"):
        raise HTTPException(status_code=404, detail="not found")
    manager = request.app.state.device_manager
    handle = accept_command(
        manager, manager.room_device_ids(room), action, room_toggle=True
    )
    record = await handle.wait()
    response.headers["X-Command-ID"] = handle.id
    response.headers["X-Command-Status"] = record.status
    return [result.state for result in record.results if result.state is not None]
