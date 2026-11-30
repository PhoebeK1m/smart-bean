import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from app.devices import tuya
from app.devices.manager import DeviceManager
from scripts import discover_tuya
from tests.test_api import make_app


@pytest.fixture
def outlet(monkeypatch):
    fake = Mock()
    fake.status.return_value = {"dps": {"20": False}}
    fake.set_status.return_value = {}
    constructor = Mock(return_value=fake)
    monkeypatch.setattr(tuya.tinytuya, "OutletDevice", constructor)
    monkeypatch.setenv("BEAN_TUYA_KEY_TEST", "fake-key-for-tests")
    return fake, constructor


def device():
    return tuya.TuyaDevice(
        id="lamp",
        name="Lamp",
        capabilities=["switch"],
        dev_id="device123",
        address="192.168.1.50",
        local_key_env="BEAN_TUYA_KEY_TEST",
        version=3.5,
        switch_dps=20,
    )


async def test_tuya_control_uses_key_and_configured_datapoint(outlet):
    fake, constructor = outlet
    lamp = device()
    constructor.assert_called_once_with(
        "device123", "192.168.1.50", "fake-key-for-tests", version=3.5
    )
    assert (await lamp.get_state()).on is False
    assert (await lamp.turn_on()).on is True
    fake.set_status.assert_called_with(True, 20)
    assert (await lamp.turn_off()).on is False
    fake.set_status.assert_called_with(False, 20)
    assert (await lamp.toggle()).on is True


@pytest.mark.parametrize(
    "payload",
    [None, {"Error": "offline"}, {}, {"dps": {"1": True}}, {"dps": {"20": "false"}}],
)
async def test_bad_status_is_offline_and_toggle_does_not_send_command(outlet, payload):
    fake, _ = outlet
    fake.status.return_value = payload
    result = await device().toggle()
    assert not result.online
    assert result.on is None
    fake.set_status.assert_not_called()


async def test_protocol_exception_and_command_error_are_offline(outlet, caplog):
    fake, _ = outlet
    fake.status.side_effect = RuntimeError("sensitive-payload")
    assert not (await device().get_state()).online
    assert "sensitive-payload" not in caplog.text
    fake.set_status.return_value = {"Error": "timeout"}
    assert not (await device().turn_on()).online


async def test_wrong_power_datapoint_suggests_only_boolean_ids(outlet):
    fake, _ = outlet
    fake.status.return_value = {
        "dps": {
            "1": False,
            "2": 42,
            "3": "private-value",
            "secret-field": True,
            "999": True,
        }
    }
    result = await device().get_state()  # Configured for datapoint 20.
    assert not result.online
    assert "Boolean datapoints reported: 1." in result.error
    assert "private-value" not in result.error
    assert "secret-field" not in result.error
    assert "999" not in result.error
    fake.set_status.assert_not_called()


async def test_missing_key_keeps_device_visible_but_offline(outlet, monkeypatch):
    _, constructor = outlet
    monkeypatch.delenv("BEAN_TUYA_KEY_TEST")
    manager = DeviceManager(
        configs=[
            {
                "id": "lamp",
                "name": "Lamp",
                "type": "tuya",
                "dev_id": "device123",
                "address": "192.168.1.50",
                "local_key_env": "BEAN_TUYA_KEY_TEST",
            }
        ]
    )
    await manager.refresh_all()
    assert len(manager.list_states()) == 1
    assert not manager.get_state("lamp").online
    constructor.assert_not_called()


def test_tuya_create_persists_only_key_reference_and_controls(
    outlet, tmp_path, monkeypatch
):
    # Model actual writes, so independent confirmation reads see the new state.
    fake, _ = outlet

    def set_status(on, switch):
        fake.status.return_value = {"dps": {str(switch): on}}
        return {}

    fake.set_status.side_effect = set_status
    app, path = make_app(tmp_path, monkeypatch, [])
    payload = {
        "name": "Lamp",
        "type": "tuya",
        "dev_id": "device123",
        "address": "192.168.1.50",
        "local_key_env": "BEAN_TUYA_KEY_TEST",
        "version": 3.5,
        "switch_dps": 20,
        "room": "Office",
    }
    with TestClient(app) as client:
        response = client.post("/api/devices", json=payload)
        assert response.status_code == 201
        assert response.json()["online"]
        assert client.post("/api/devices/lamp/on").json()["on"] is True
        assert client.post("/api/rooms/Office/off").json()[0]["on"] is False
        assert "fake-key" not in response.text
    saved = json.loads(path.read_text())[0]
    assert saved["local_key_env"] == "BEAN_TUYA_KEY_TEST"
    assert "local_key" not in saved
    assert "fake-key" not in path.read_text()


def test_discovery_output_uses_lan_ip_and_never_contains_keys():
    match = SimpleNamespace(
        id="device123",
        cloud=SimpleNamespace(
            name="Lamp", local_key="sensitive-key", wan_ip="203.0.113.7"
        ),
        lan=SimpleNamespace(ip="192.168.1.50", version="3.5"),
    )
    entries, keys = discover_tuya.bean_entries([match])
    assert entries[0]["address"] == "192.168.1.50"
    assert entries[0]["version"] == 3.5
    assert keys[entries[0]["local_key_env"]] == "sensitive-key"
    assert "sensitive-key" not in json.dumps(entries)
    match.cloud.name = "Renamed"
    assert (
        discover_tuya.bean_entries([match])[0][0]["local_key_env"]
        == entries[0]["local_key_env"]
    )
    match.lan.version = ""
    assert discover_tuya.bean_entries([match]) == ([], {})
