import asyncio
import json
import os
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient

from app.devices.manager import DeviceManager
from app.devices.onboarding import merge_discovered_configs, save_catalog
from app.devices.setup_service import DeviceSetupService
from app.routers import device_setup
from tests.test_api import BASE_CONFIGS, make_app
from tests.test_device_edit import TUYA


def test_merge_preserves_customizations_and_absent_devices_and_deduplicates():
    existing = dict(TUYA, name="Reading lamp", room="Study", switch_dps=20)
    discovered = dict(TUYA, name="Factory name", address="192.0.2.12", switch_dps=1)
    other = dict(TUYA, id="absent", dev_id="absent")
    updated, imported = merge_discovered_configs(
        [*BASE_CONFIGS, existing, other], [discovered, discovered]
    )
    assert updated == [*BASE_CONFIGS, dict(existing, address="192.0.2.12"), other]
    assert imported == [updated[1]]
    assert existing["address"] == TUYA["address"]


def test_merge_avoids_id_collisions_and_never_adds_raw_credentials():
    first, _ = merge_discovered_configs([], [TUYA])
    collision = dict(BASE_CONFIGS[0], id=first[0]["id"])
    updated, imported = merge_discovered_configs(
        [collision], [dict(TUYA, local_key="raw-key", token="raw-token")]
    )
    assert imported[0]["id"] == collision["id"] + "-2"
    assert updated[0] == collision
    assert "raw-" not in json.dumps(updated)


@pytest.fixture
def setup_app(tmp_path, monkeypatch):
    # Keep any process-local injected test keys contained to this test.
    monkeypatch.setenv(TUYA["local_key_env"], "")
    app, config_path = make_app(tmp_path, monkeypatch, BASE_CONFIGS)
    app.include_router(device_setup.router)
    catalog_path = tmp_path / "discovered.json"
    app.state.discovery_catalog_path = catalog_path
    app.state.device_setup = DeviceSetupService(
        app.state.device_manager,
        catalog_path=catalog_path,
        keys_path=tmp_path / "secrets" / "tuya.env",
    )
    save_catalog([TUYA], catalog_path)
    monkeypatch.setattr(
        "app.devices.setup_service.load_encrypted_keys",
        AsyncMock(return_value={TUYA["local_key_env"]: "new-test-key"}),
    )
    return app, config_path


def test_reload_imports_into_file_and_running_app_without_restart(setup_app):
    app, path = setup_app
    with TestClient(app) as client:
        response = client.post("/api/device-setup/import")
        assert response.status_code == 200
        assert response.json() == {"count": 1}
        saved = json.loads(path.read_text())
        assert saved[0] == BASE_CONFIGS[0]
        device_id = saved[1]["id"]
        state = client.get(f"/api/devices/{device_id}").json()
        assert state["name"] == TUYA["name"]
        catalog = client.get("/api/device-setup/discovered").json()
        assert catalog["devices"][0]["configured_id"] == device_id
        assert catalog["devices"][0]["key_available"] is True
        assert "new-test-key" not in path.read_text() + json.dumps(catalog)
        assert app.state.device_manager._devices[device_id]._device is not None
        assert client.post("/api/device-setup/import").status_code == 200
        assert len(json.loads(path.read_text())) == 2


def test_failed_import_preserves_file_runtime_and_previous_key(setup_app, monkeypatch):
    app, path = setup_app
    path.write_text(json.dumps(BASE_CONFIGS))
    original = path.read_bytes()
    monkeypatch.setenv(TUYA["local_key_env"], "previous-test-key")
    monkeypatch.setattr(
        "app.devices.manager.save_device_configs",
        Mock(side_effect=OSError("private-secret-error")),
    )
    with TestClient(app) as client:
        response = client.post("/api/device-setup/import")
        assert response.status_code == 503
        assert "private-secret-error" not in response.text
        assert len(client.get("/api/devices").json()) == 1
    assert path.read_bytes() == original
    assert os.environ[TUYA["local_key_env"]] == "previous-test-key"
    assert not app.state.device_manager._resolvers


def test_demo_rejects_discovery_and_import_before_any_secret_access(
    setup_app, monkeypatch
):
    app, _ = setup_app
    app.state.discovery_catalog_path = None
    load = AsyncMock(side_effect=AssertionError("must not read secrets"))
    monkeypatch.setattr("app.devices.setup_service.load_encrypted_keys", load)
    with TestClient(app) as client:
        assert client.post("/api/device-setup/import").status_code == 403
        assert (
            client.post(
                "/api/device-setup/discovery", json={"user_code": "test"}
            ).status_code
            == 403
        )
        assert client.get("/api/device-setup/discovery").status_code == 403
        assert client.delete("/api/device-setup/discovery").status_code == 403
    load.assert_not_awaited()


async def test_import_waits_for_existing_device_ownership(tmp_path, monkeypatch):
    monkeypatch.setenv(TUYA["local_key_env"], "")
    manager = DeviceManager([TUYA], config_path=tmp_path / "devices.json")
    previous = manager._devices[TUYA["id"]]
    async with manager._locks[TUYA["id"]]:
        pending = asyncio.create_task(
            manager.import_discovered(
                [dict(TUYA, address="192.0.2.30")],
                keys={TUYA["local_key_env"]: "replacement-key"},
            )
        )
        await asyncio.sleep(0)
        assert not pending.done()
        assert manager._devices[TUYA["id"]] is previous
        assert os.environ[TUYA["local_key_env"]] == ""
    await pending
    assert manager._devices[TUYA["id"]] is not previous
    assert manager.get_config(TUYA["id"])["address"] == "192.0.2.30"
    await manager.stop_polling()


def fake_worker(events, *, finish=True, returncode=0):
    process = Mock(returncode=None)
    process.stdin.drain = AsyncMock()
    process.stdout = asyncio.StreamReader()
    for event in events:
        process.stdout.feed_data(json.dumps(event).encode() + b"\n")
    if finish:
        process.stdout.feed_eof()

    async def wait():
        process.returncode = returncode
        return returncode

    process.wait = AsyncMock(side_effect=wait)
    return process


async def test_browser_worker_imports_once_and_clears_qr(monkeypatch):
    process = fake_worker(
        [
            {"status": "waiting", "qr": "data:image/svg+xml;base64,QR"},
            {"status": "scanning"},
            {"status": "complete"},
        ]
    )
    spawn = AsyncMock(return_value=process)
    monkeypatch.setattr("asyncio.create_subprocess_exec", spawn)
    service = DeviceSetupService(Mock())
    service._import_results = AsyncMock(return_value=2)
    await service._run("private-user-code", None)
    assert service.status == {"status": "complete", "count": 2}
    service._import_results.assert_awaited_once()
    assert "private-user-code" not in str(spawn.call_args)


async def test_empty_or_failed_worker_never_imports_old_catalog(monkeypatch):
    service = DeviceSetupService(Mock())
    service._import_results = AsyncMock()
    for events, code, expected in [
        ([{"status": "empty"}], 0, "empty"),
        ([{"status": "waiting", "qr": "private-qr"}], 1, "error"),
    ]:
        process = fake_worker(events, returncode=code)
        monkeypatch.setattr(
            "asyncio.create_subprocess_exec", AsyncMock(return_value=process)
        )
        await service._run("private-user-code", None)
        assert service.status["status"] == expected
        assert "private-" not in json.dumps(service.status)
    service._import_results.assert_not_awaited()


async def test_browser_discovery_is_single_flight_and_cancellable(monkeypatch):
    process = fake_worker([{"status": "waiting", "qr": "private-qr"}], finish=False)
    monkeypatch.setattr(
        "asyncio.create_subprocess_exec", AsyncMock(return_value=process)
    )
    monkeypatch.setattr("importlib.util.find_spec", lambda name: True)
    service = DeviceSetupService(Mock())
    service.start("private-user-code", None)
    await asyncio.sleep(0)
    assert service.status["status"] == "waiting"
    with pytest.raises(ValueError, match="already running"):
        service.start("other", None)
    with pytest.raises(ValueError, match="finish"):
        await service.import_results()
    await service.close()
    process.kill.assert_called_once()
    process.wait.assert_awaited_once()
    assert service.status == {"status": "cancelled"}
    assert not service.busy
