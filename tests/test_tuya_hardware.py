"""Opt-in, read-only stale-address recovery using a temporary config file."""

import json
import os
from unittest.mock import AsyncMock

import pytest

from app.config import DEVICES_CONFIG_PATH
from app.devices import manager as manager_module
from app.devices.manager import DeviceManager


@pytest.mark.skipif(
    os.environ.get("BEAN_TEST_TUYA_HARDWARE") != "1",
    reason="Requires paired LAN hardware and injected keys; opt in explicitly",
)
async def test_real_plug_recovers_stale_address_and_survives_restart(
    tmp_path, monkeypatch
):
    configs = json.loads(DEVICES_CONFIG_PATH.read_text())
    selected = os.environ.get("BEAN_TEST_TUYA_DEVICE_ID")
    devices = [
        entry
        for entry in configs
        if entry.get("type") == "tuya"
        and not entry.get("disabled")
        and (selected is None or entry["id"] == selected)
    ]
    assert len(devices) == 1, "Set BEAN_TEST_TUYA_DEVICE_ID to select one enabled plug"
    entry = devices[0]
    assert os.environ.get(entry["local_key_env"]), "Run through with-secrets"
    # TEST-NET-1 deliberately cannot be the plug's valid LAN address.
    stale = dict(entry, address="192.0.2.1")
    config_path = tmp_path / "devices.json"
    config_path.write_text(json.dumps([stale]))
    monkeypatch.setattr(manager_module, "DEVICES_CONFIG_PATH", config_path)
    manager = DeviceManager([stale])
    try:
        await manager.refresh_all()
        state = manager.get_state(entry["id"])
        assert state.online, state.error
        saved = json.loads(config_path.read_text())
        assert saved[0]["address"] != stale["address"]
        assert saved[0] == dict(entry, address=saved[0]["address"])
    finally:
        await manager.stop_polling()

    restarted = DeviceManager(saved)
    restarted._discovery.discover = AsyncMock(
        side_effect=AssertionError("Unexpected scan after restart")
    )
    try:
        await restarted.refresh_all()
        assert restarted.get_state(entry["id"]).online
        restarted._discovery.discover.assert_not_called()
    finally:
        await restarted.stop_polling()
