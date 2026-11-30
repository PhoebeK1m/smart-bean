"""Read discovery suggestions without exposing decrypted device credentials."""

import os

from fastapi import APIRouter, HTTPException, Request, Response

from app.devices.onboarding import CATALOG_PATH, load_catalog

router = APIRouter(prefix="/api/device-setup", tags=["device setup"])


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
