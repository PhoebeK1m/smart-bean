"""Read discovery suggestions without exposing decrypted device credentials."""

import os

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.devices.onboarding import CATALOG_PATH, load_catalog

router = APIRouter(prefix="/api/device-setup", tags=["device setup"])


class DiscoveryRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    user_code: str = Field(min_length=1, max_length=128)
    age: str | None = Field(default=None, max_length=256)


def setup_service(request: Request):
    service = getattr(request.app.state, "device_setup", None)
    if (
        service is None
        or getattr(request.app.state, "discovery_catalog_path", CATALOG_PATH) is None
    ):
        raise HTTPException(403, "Physical-device setup is unavailable in this app")
    return service


@router.post("/discovery", status_code=202)
async def start_discovery(payload: DiscoveryRequest, request: Request):
    service = setup_service(request)
    try:
        service.start(payload.user_code, payload.age or None)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    return dict(service.status)


@router.get("/discovery")
async def discovery_status(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return dict(setup_service(request).status)


@router.delete("/discovery")
async def cancel_discovery(request: Request):
    service = setup_service(request)
    await service.close()
    return dict(service.status)


@router.post("/import")
async def import_results(request: Request):
    service = setup_service(request)
    if service.busy:
        raise HTTPException(
            409, "Wait for discovery to finish before reloading results"
        )
    try:
        count = await service.import_results()
    except Exception:
        raise HTTPException(
            503,
            "Could not load discovered devices. Check SOPS/age and with-secrets setup, then retry.",
        ) from None
    return {"count": count}


@router.get("/discovered")
async def discovered(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    path = getattr(request.app.state, "discovery_catalog_path", CATALOG_PATH)
    if path is None:  # Isolated demo never reads household discovery files.
        return {"available": False, "discovered_at": None, "devices": []}
    try:
        catalog = load_catalog(path)
    except (OSError, ValueError):
        raise HTTPException(
            503, "Could not read discovery results; run setup again"
        ) from None
    if catalog is None:
        return {"available": True, "discovered_at": None, "devices": []}
    manager = request.app.state.device_manager
    configured = {
        config["dev_id"]: config["id"]
        for state in manager.list_states()
        if (config := manager.get_config(state.id))["type"] == "tuya"
    }
    return {
        "available": True,
        "discovered_at": catalog.discovered_at,
        "devices": [
            {
                **device.model_dump(),
                "configured_id": configured.get(device.dev_id),
                "key_available": bool(os.environ.get(device.local_key_env)),
            }
            for device in catalog.devices
        ],
    }
