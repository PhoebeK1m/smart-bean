import asyncio
import json
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient

from app.devices import manager as manager_module
from app.devices import tuya
from tests.test_api import BASE_CONFIGS, make_app

TUYA = {
    "id": "plug",
    "name": "Plug",
    "type": "tuya",
    "room": "Office",
    "dev_id": "paired-id",
    "address": "192.168.0.187",
    "local_key_env": "BEAN_TUYA_KEY_TEST",
    "version": 3.5,
    "switch_dps": 1,
    "custom": "preserve-me",
}


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("BEAN_TUYA_KEY_TEST", "fake-secret")
    client = Mock()
    client.status.return_value = {"dps": {"1": True, "20": False}}
    monkeypatch.setattr(tuya.tinytuya, "OutletDevice", Mock(return_value=client))
    app, path = make_app(tmp_path, monkeypatch, [dict(TUYA), *BASE_CONFIGS])
    return app, path, client


def test_config_prefills_only_safe_fields(app):
    application, _, _ = app
    application.state.device_manager._configs[0]["local_key"] = "must-not-leak"
    with TestClient(application) as client:
        response = client.get("/api/devices/plug/config")
        assert response.status_code == 200
        assert response.json()["address"] == TUYA["address"]
        assert response.json()["local_key_env"] == TUYA["local_key_env"]
        assert "local_key" not in response.json()
        assert "fake-secret" not in response.text
        assert "must-not-leak" not in response.text


def test_edit_preserves_id_custom_fields_and_other_devices(app):
    application, path, device = app
    old_resolver = application.state.device_manager._resolvers["plug"]
    with TestClient(application) as client:
        response = client.patch(
            "/api/devices/plug",
            json={
                "name": "Reading Lamp",
                "room": None,
                "address": "192.168.0.204",
                "switch_dps": 20,
            },
        )
        assert response.status_code == 200
        assert response.json()["id"] == "plug"
        assert response.json()["name"] == "Reading Lamp"
        assert response.json()["room"] is None
        assert response.json()["on"] is False
        assert (
            client.get("/api/devices/plug/config").json()["address"] == "192.168.0.204"
        )
        assert len(client.get("/api/devices").json()) == 2
    entries = json.loads(path.read_text())
    assert entries[0] == dict(
        TUYA, name="Reading Lamp", room=None, address="192.168.0.204", switch_dps=20
    )
    assert entries[1:] == BASE_CONFIGS
    assert old_resolver._closed
    assert application.state.device_manager._resolvers["plug"] is not old_resolver
    device.set_status.assert_not_called()


@pytest.mark.parametrize(
    "payload",
    [
        {"name": "   "},
        {"name": None},
        {"address": ""},
        {"address": None},
        {"dev_id": ""},
        {"version": 9},
        {"switch_dps": 0},
        {"local_key_env": "plaintext-key"},
        {"type": "mock"},
        {"id": "new-id"},
        {"local_key": "fake-secret"},
    ],
)
def test_invalid_edits_do_not_mutate_config(app, payload):
    application, path, _ = app
    before = application.state.device_manager.get_config("plug")
    with TestClient(application) as client:
        assert client.patch("/api/devices/plug", json=payload).status_code == 422
    assert application.state.device_manager.get_config("plug") == before
    assert not path.exists()


def test_unknown_device_returns_404(app):
    application, _, _ = app
    with TestClient(application) as client:
        assert client.get("/api/devices/missing/config").status_code == 404
        assert (
            client.patch("/api/devices/missing", json={"name": "New"}).status_code
            == 404
        )


def test_existing_mock_can_be_renamed_without_resetting_power(app):
    application, path, _ = app
    with TestClient(application) as client:
        assert client.post("/api/devices/desk/on").json()["on"]
        response = client.patch(
            "/api/devices/desk", json={"name": "Desk Two", "room": "STUDY"}
        )
        assert response.status_code == 200
        assert response.json()["on"] is True
        assert response.json()["name"] == "Desk Two"
        assert (
            client.patch(
                "/api/devices/desk", json={"address": "192.168.0.1"}
            ).status_code
            == 400
        )
    assert json.loads(path.read_text())[1]["initial_on"] is False


def test_failed_save_preserves_runtime_and_resolver(app, monkeypatch):
    application, _, _ = app
    manager = application.state.device_manager
    old_device = manager._devices["plug"]
    old_resolver = manager._resolvers["plug"]
    monkeypatch.setattr(
        manager_module, "save_device_configs", Mock(side_effect=OSError("disk full"))
    )
    with TestClient(application) as client:
        assert (
            client.patch("/api/devices/plug", json={"name": "Changed"}).status_code
            == 503
        )
    assert manager._devices["plug"] is old_device
    assert manager._resolvers["plug"] is old_resolver
    assert not old_resolver._closed
    assert manager.get_config("plug")["name"] == "Plug"


async def test_old_recovery_cannot_overwrite_edited_address(app):
    application, path, device = app
    manager = application.state.device_manager
    started, release = asyncio.Event(), asyncio.Event()
    old_resolver = manager._resolvers["plug"]

    async def discovery():
        started.set()
        await release.wait()
        return [{"dev_id": "paired-id", "address": "192.168.0.205"}]

    manager._discovery.discover = discovery
    old_resolver._verified = AsyncMock(return_value=True)
    recovery = asyncio.create_task(old_resolver.rediscover())
    await started.wait()
    await manager.update_device("plug", {"address": "192.168.0.204"})
    release.set()
    result = await asyncio.gather(recovery, return_exceptions=True)
    assert isinstance(result[0], Exception)
    assert json.loads(path.read_text())[0]["address"] == "192.168.0.204"
    device.set_status.assert_not_called()
