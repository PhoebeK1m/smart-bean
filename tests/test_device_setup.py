import asyncio
import json
from unittest.mock import AsyncMock, Mock

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.devices.manager import DeviceManager
from app.devices.onboarding import save_catalog
from app.routers import device_setup, devices
from tests.test_api import BASE_CONFIGS, make_app
from tests.test_device_edit import TUYA


def test_discovery_catalog_allowlists_fields_and_reports_key_availability(
    tmp_path, monkeypatch
):
    path = tmp_path / "discovered.json"
    save_catalog(
        [dict(TUYA, local_key="never-store-this", token="never-store-token")], path
    )
    text = path.read_text()
    assert "never-store" not in text
    monkeypatch.delenv(TUYA["local_key_env"], raising=False)
    app, _ = make_app(tmp_path, monkeypatch, [TUYA])
    app.include_router(device_setup.router)
    app.state.discovery_catalog_path = path
    monkeypatch.setenv(TUYA["local_key_env"], "never-return-this")
    with TestClient(app) as client:
        response = client.get("/api/device-setup/discovered")
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        candidate = response.json()["devices"][0]
        assert candidate["configured_id"] == "plug"
        assert candidate["key_available"] is True
        assert candidate["address"] == TUYA["address"]
        assert "never-" not in response.text
        monkeypatch.delenv(TUYA["local_key_env"])
        assert not client.get("/api/device-setup/discovered").json()["devices"][0][
            "key_available"
        ]


def test_missing_broken_and_disabled_discovery_catalog(tmp_path, monkeypatch):
    app, _ = make_app(tmp_path, monkeypatch, [])
    app.include_router(device_setup.router)
    path = tmp_path / "discovered.json"
    app.state.discovery_catalog_path = path
    with TestClient(app) as client:
        assert client.get("/api/device-setup/discovered").json()["devices"] == []
        path.write_text('{"raw-secret":"must-not-leak"')
        response = client.get("/api/device-setup/discovered")
        assert response.status_code == 503
        assert "must-not-leak" not in response.text
        app.state.discovery_catalog_path = None
        assert client.get("/api/device-setup/discovered").json() == {
            "available": False,
            "devices": [],
            "discovered_at": None,
        }


def test_duplicate_physical_connection_is_rejected_on_create_and_edit(
    tmp_path, monkeypatch
):
    # Missing injected keys means no network I/O; duplicate checks precede adapters.
    monkeypatch.delenv(TUYA["local_key_env"], raising=False)
    other = dict(TUYA, id="other", dev_id="other-physical-device")
    app, path = make_app(tmp_path, monkeypatch, [TUYA, other])
    with TestClient(app) as client:
        assert client.post("/api/devices", json=TUYA).status_code == 400
        response = client.patch("/api/devices/other", json={"dev_id": TUYA["dev_id"]})
        assert response.status_code == 400
        assert "already configured" in response.json()["detail"]
    assert not path.exists()
    assert app.state.device_manager.get_config("other")["dev_id"] == other["dev_id"]


async def test_simultaneous_adds_cannot_duplicate_physical_device(
    tmp_path, monkeypatch
):
    monkeypatch.delenv(TUYA["local_key_env"], raising=False)
    path = tmp_path / "devices.json"
    manager = DeviceManager([], config_path=path)
    results = await asyncio.gather(
        manager.add_device(TUYA), manager.add_device(TUYA), return_exceptions=True
    )
    assert sum(isinstance(result, ValueError) for result in results) == 1
    assert len(json.loads(path.read_text())) == 1
    await manager.stop_polling()


def test_connection_check_only_reads_and_sanitizes_failures(tmp_path, monkeypatch):
    app, _ = make_app(tmp_path, monkeypatch, BASE_CONFIGS)
    manager = app.state.device_manager
    device = manager._devices["desk"]
    device.turn_on = AsyncMock(side_effect=AssertionError("must not write"))
    device.turn_off = AsyncMock(side_effect=AssertionError("must not write"))
    with TestClient(app) as client:
        response = client.post("/api/devices/desk/check")
        assert response.status_code == 200
        assert response.json()["online"] and not response.json()["on"]
        assert response.json()["revision"] > 0
        assert client.post("/api/devices/missing/check").status_code == 404
        device.get_state = AsyncMock(side_effect=RuntimeError("never-echo-credential"))
        response = client.post("/api/devices/desk/check")
        assert response.status_code == 503
        assert "never-echo" not in response.text
    device.turn_on.assert_not_called()
    device.turn_off.assert_not_called()


async def test_connection_check_waits_for_command_ownership(monkeypatch):
    manager = DeviceManager(BASE_CONFIGS)
    await manager.refresh_all()
    device = manager._devices["desk"]
    write_started, release, check_started = (
        asyncio.Event(),
        asyncio.Event(),
        asyncio.Event(),
    )
    original_write, original_refresh = device.turn_on, manager.refresh_device

    async def write():
        write_started.set()
        await release.wait()
        return await original_write()

    async def check(id):
        check_started.set()
        return await original_refresh(id)

    device.turn_on = write
    manager.refresh_device = check
    app = FastAPI()
    app.include_router(devices.router)
    app.state.device_manager = manager
    command = manager.submit_command(["desk"], "on")
    await write_started.wait()
    device.get_state = AsyncMock(wraps=device.get_state)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        pending = asyncio.create_task(client.post("/api/devices/desk/check"))
        await check_started.wait()
        assert not pending.done()
        device.get_state.assert_not_called()
        release.set()
        assert (await command.wait()).status == "completed"
        assert (await pending).json()["on"] is True
        assert device.get_state.await_count == 2  # Confirmation, then connection check.
    await manager.stop_polling()


def test_failed_create_save_is_sanitized(tmp_path, monkeypatch):
    app, _ = make_app(tmp_path, monkeypatch, [])
    monkeypatch.setattr(
        "app.devices.manager.save_device_configs",
        Mock(side_effect=OSError("private-path")),
    )
    with TestClient(app) as client:
        response = client.post("/api/devices", json={"name": "Lamp", "type": "mock"})
        assert response.status_code == 503
        assert "private-path" not in response.text
        assert client.get("/api/devices").json() == []


async def test_failed_tuya_save_does_not_register_or_replace_resolver(
    tmp_path, monkeypatch
):
    monkeypatch.delenv(TUYA["local_key_env"], raising=False)
    manager = DeviceManager([], config_path=tmp_path / "devices.json")
    monkeypatch.setattr(
        "app.devices.manager.save_device_configs",
        Mock(side_effect=OSError("disk full")),
    )
    try:
        await manager.add_device(TUYA)
        raise AssertionError("Save should fail")
    except OSError:
        pass
    assert manager._resolvers == {}
    assert not manager.has_device("plug")
    await manager.stop_polling()
