import asyncio
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.devices.manager as manager_module
from app.devices.manager import DeviceManager
from app.routers import devices as devices_router
from app.routers import rooms as rooms_router

BASE_CONFIGS = [
    {"id": "desk", "name": "Desk", "type": "mock", "room": "OFFICE", "initial_on": False},
]

ROOM_CONFIGS = [
    {"id": "lamp1", "name": "Lamp 1", "type": "mock", "room": "LIVING ROOM", "initial_on": False},
    {"id": "lamp2", "name": "Lamp 2", "type": "mock", "room": "LIVING ROOM", "initial_on": False},
]


def make_app(tmp_path, monkeypatch, configs):
    config_path = tmp_path / "devices.json"
    monkeypatch.setattr(manager_module, "DEVICES_CONFIG_PATH", config_path)

    manager = DeviceManager(configs=list(configs))
    asyncio.run(manager.refresh_all())

    test_app = FastAPI()
    test_app.include_router(devices_router.router)
    test_app.include_router(rooms_router.router)
    test_app.state.device_manager = manager
    return test_app, config_path


def test_create_mock_device_persists_to_disk(tmp_path, monkeypatch):
    app, config_path = make_app(tmp_path, monkeypatch, BASE_CONFIGS)
    with TestClient(app) as client:
        res = client.post("/api/devices", json={"name": "Hallway Light", "type": "mock", "room": "HALLWAY"})
        assert res.status_code == 201
        body = res.json()
        assert body["id"] == "hallway-light"
        assert body["room"] == "HALLWAY"
        assert body["online"] is True
        assert body["on"] is False

        listed = client.get("/api/devices").json()
        assert {d["id"] for d in listed} == {"desk", "hallway-light"}

    saved = json.loads(config_path.read_text())
    assert {e["id"] for e in saved} == {"desk", "hallway-light"}


def test_create_device_id_collision_gets_suffixed(tmp_path, monkeypatch):
    app, _ = make_app(tmp_path, monkeypatch, BASE_CONFIGS)
    with TestClient(app) as client:
        res = client.post("/api/devices", json={"name": "Desk", "type": "mock"})
        assert res.status_code == 201
        assert res.json()["id"] == "desk-2"


def test_create_tuya_device_requires_connection_details(tmp_path, monkeypatch):
    app, _ = make_app(tmp_path, monkeypatch, [])
    with TestClient(app) as client:
        res = client.post("/api/devices", json={"name": "Real Plug", "type": "tuya"})
        assert res.status_code == 400


def test_delete_device_removes_it_and_persists(tmp_path, monkeypatch):
    app, config_path = make_app(tmp_path, monkeypatch, BASE_CONFIGS)
    with TestClient(app) as client:
        res = client.delete("/api/devices/desk")
        assert res.status_code == 204

        listed = client.get("/api/devices").json()
        assert listed == []

    saved = json.loads(config_path.read_text())
    assert saved == []


def test_delete_unknown_device_is_404(tmp_path, monkeypatch):
    app, _ = make_app(tmp_path, monkeypatch, [])
    with TestClient(app) as client:
        res = client.delete("/api/devices/nope")
        assert res.status_code == 404


def test_room_toggle_flips_every_device_in_room(tmp_path, monkeypatch):
    app, _ = make_app(tmp_path, monkeypatch, ROOM_CONFIGS)
    with TestClient(app) as client:
        res = client.post("/api/rooms/LIVING ROOM/toggle")
        assert res.status_code == 200
        body = res.json()
        assert {d["id"] for d in body} == {"lamp1", "lamp2"}
        assert all(d["on"] is True for d in body)

        res = client.post("/api/rooms/LIVING ROOM/toggle")
        assert all(d["on"] is False for d in res.json())


def test_room_command_unknown_room_is_404(tmp_path, monkeypatch):
    app, _ = make_app(tmp_path, monkeypatch, ROOM_CONFIGS)
    with TestClient(app) as client:
        res = client.post("/api/rooms/NOWHERE/toggle")
        assert res.status_code == 404


def test_room_command_invalid_action_is_404(tmp_path, monkeypatch):
    app, _ = make_app(tmp_path, monkeypatch, ROOM_CONFIGS)
    with TestClient(app) as client:
        res = client.post("/api/rooms/LIVING ROOM/explode")
        assert res.status_code == 404
