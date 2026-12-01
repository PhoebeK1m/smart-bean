import asyncio
import re

from fastapi import APIRouter, HTTPException, Request, Response

from app.routers.commands import accept_command
from app.schemas import (
    DeviceConfigResponse,
    DeviceCreateRequest,
    DeviceState,
    DeviceUpdateRequest,
)

router = APIRouter(prefix="/api/devices", tags=["devices"])


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    return slug or "device"


def _entry_from_create_request(payload: DeviceCreateRequest) -> dict:
    entry = {
        "id": _slugify(payload.name),
        "name": payload.name,
        "type": payload.type,
        "capabilities": payload.capabilities,
        "room": payload.room,
    }
    if payload.category is not None:
        entry["category"] = payload.category
    if payload.subtype is not None:
        entry["subtype"] = payload.subtype
    if payload.type == "mock":
        entry["initial_on"] = payload.initial_on
        entry["simulate_offline"] = payload.simulate_offline
    else:
        if not (payload.dev_id and payload.address and payload.local_key_env):
            raise HTTPException(
                status_code=400,
                detail="dev_id, address, and local_key_env are required for a Tuya device",
            )
        entry["dev_id"] = payload.dev_id
        entry["address"] = payload.address
        entry["local_key_env"] = payload.local_key_env
        entry["version"] = payload.version
        entry["switch_dps"] = payload.switch_dps
    return entry


@router.get("", response_model=list[DeviceState])
async def list_devices(request: Request, response: Response):
    manager = request.app.state.device_manager
    response.headers["X-Bean-Revision"] = str(manager.revision)
    response.headers["X-Bean-Epoch"] = manager.epoch
    response.headers["Cache-Control"] = "no-store"
    return manager.list_states()


@router.post("", response_model=DeviceState, status_code=201)
async def create_device(payload: DeviceCreateRequest, request: Request):
    manager = request.app.state.device_manager
    entry = _entry_from_create_request(payload)
    try:
        return await manager.add_device(entry)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except OSError:
        raise HTTPException(503, "Could not save device configuration") from None


@router.get("/{device_id}", response_model=DeviceState)
async def get_device(device_id: str, request: Request):
    manager = request.app.state.device_manager
    state = manager.get_state(device_id)
    if state is None:
        raise HTTPException(status_code=404, detail="device not found")
    return state


@router.get("/{device_id}/config", response_model=DeviceConfigResponse)
async def get_device_config(device_id: str, request: Request):
    try:
        return request.app.state.device_manager.get_config(device_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="device not found") from None


@router.post("/{device_id}/check", response_model=DeviceState)
async def check_connection(device_id: str, request: Request):
    """Observe/recover the saved connection without issuing a power command."""
    try:
        async with asyncio.timeout(30):
            return await request.app.state.device_manager.refresh_device(device_id)
    except KeyError:
        raise HTTPException(
            404, "Device was removed or replaced; refresh the list"
        ) from None
    except TimeoutError:
        raise HTTPException(
            504, "Connection check timed out. Check power and Wi-Fi, then try again."
        ) from None
    except Exception:
        raise HTTPException(
            503, "Connection check failed. Check power and connection details."
        ) from None


@router.patch("/{device_id}", response_model=DeviceState)
async def update_device(device_id: str, payload: DeviceUpdateRequest, request: Request):
    try:
        return await request.app.state.device_manager.update_device(
            device_id, payload.model_dump(exclude_unset=True)
        )
    except KeyError:
        raise HTTPException(status_code=404, detail="device not found") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except OSError:
        raise HTTPException(
            status_code=503, detail="Could not save device configuration"
        ) from None


async def _command(
    device_id: str, action: str, request: Request, response: Response
) -> DeviceState:
    manager = request.app.state.device_manager
    if not manager.has_device(device_id):
        raise HTTPException(status_code=404, detail="device not found")
    handle = accept_command(manager, [device_id], action)
    record = await handle.wait()
    response.headers["X-Command-ID"] = handle.id
    response.headers["X-Command-Status"] = record.status
    state = record.results[0].state
    if state is None:
        raise HTTPException(409, {"command_id": handle.id, "status": record.status})
    return state


@router.post("/{device_id}/on", response_model=DeviceState)
async def turn_on(device_id: str, request: Request, response: Response):
    return await _command(device_id, "on", request, response)


@router.post("/{device_id}/off", response_model=DeviceState)
async def turn_off(device_id: str, request: Request, response: Response):
    return await _command(device_id, "off", request, response)


@router.post("/{device_id}/toggle", response_model=DeviceState)
async def toggle(device_id: str, request: Request, response: Response):
    return await _command(device_id, "toggle", request, response)


@router.delete("/{device_id}", status_code=204)
async def delete_device(device_id: str, request: Request):
    manager = request.app.state.device_manager
    try:
        await manager.remove_device(device_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="device not found")
