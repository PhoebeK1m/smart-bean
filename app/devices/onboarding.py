"""Allowlisted discovery suggestions; local keys never enter this catalog."""

import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from app.config import CONFIG_DIR
from app.schemas import DeviceCreateRequest

CATALOG_PATH = CONFIG_DIR / "discovered_devices.json"


class DiscoveredDevice(DeviceCreateRequest):
    type: Literal["tuya"] = "tuya"
    dev_id: str = Field(min_length=1)
    address: str = Field(min_length=1)
    local_key_env: str = Field(pattern=r"^BEAN_TUYA_KEY_[A-Z0-9_]+$")


class DiscoveryCatalog(BaseModel):
    discovered_at: datetime
    devices: list[DiscoveredDevice] = Field(max_length=256)


def save_catalog(entries: list[dict], path: Path) -> None:
    # Pydantic drops unknown fields before serialization: even accidental raw
    # bridge objects cannot persist local_key, tokens, or other extra metadata.
    catalog = DiscoveryCatalog(
        discovered_at=datetime.now(UTC),
        devices=[DiscoveredDevice.model_validate(entry) for entry in entries],
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=".discovery-")
    try:
        with os.fdopen(descriptor, "w") as stream:
            stream.write(catalog.model_dump_json(indent=2) + "\n")
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def load_catalog(path: Path) -> DiscoveryCatalog | None:
    if not path.exists():
        return None
    if path.stat().st_size > 1_000_000:
        raise ValueError("Discovery catalog is too large")
    return DiscoveryCatalog.model_validate(json.loads(path.read_text()))
