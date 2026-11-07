import asyncio
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from starlette.websockets import WebSocketDisconnect

from app.config import Settings
from app.routers.wake import router


class Worker:
    def __init__(self):
        self.returncode = None
        self.killed = False
        self.output = asyncio.Queue()
        self.output.put_nowait(b'{"event":"ready"}\n')
        self.stdin = self
        self.stdout = self

    async def readline(self):
        return await self.output.get()

    def write(self, data):
        if data == b"\1\0" * 512:
            self.output.put_nowait(b'{"event":"wake"}\n')

    async def drain(self):
        pass

    def kill(self):
        self.killed = True
        self.returncode = -9

    async def communicate(self):
        return b"", None


def setup(monkeypatch, enabled=True):
    app = FastAPI()
    app.include_router(router)
    app.state.assistant = object()
    app.state.voice = SimpleNamespace(
        settings=Settings(_env_file=None),
        _wake_lock=asyncio.Lock(),
        availability=lambda: {"wake": enabled},
    )
    workers = []

    async def launch(*args, **kwargs):
        assert args[1:3] == ("-m", "app.assistant.wake_worker")
        worker = Worker()
        workers.append(worker)
        return worker

    monkeypatch.setattr(asyncio, "create_subprocess_exec", launch)
    return app, workers


@pytest.mark.parametrize(
    "origin,enabled",
    [(None, True), ("https://evil.example", True), ("http://testserver", False)],
)
def test_wake_requires_origin_and_enabled_local_service(monkeypatch, origin, enabled):
    app, workers = setup(monkeypatch, enabled)
    with TestClient(app) as client:
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect(
                "/api/assistant/v1/wake", headers={"origin": origin} if origin else {}
            ):
                pass
    assert not workers


def test_wake_stream_returns_activation_not_transcript_and_releases_worker(monkeypatch):
    app, workers = setup(monkeypatch)
    with TestClient(app) as client:
        with client.websocket_connect(
            "/api/assistant/v1/wake", headers={"origin": "http://testserver"}
        ) as socket:
            assert socket.receive_json() == {"event": "ready"}
            socket.send_bytes(b"\1\0" * 512)
            assert socket.receive_json() == {"event": "wake"}
            with pytest.raises(WebSocketDisconnect):
                socket.receive_json()
    assert workers[0].killed
    assert not app.state.voice._wake_lock.locked()


@pytest.mark.parametrize("data", [b"", b"x", b"x" * 4098])
def test_wake_rejects_invalid_audio_and_kills_worker(monkeypatch, data):
    app, workers = setup(monkeypatch)
    with TestClient(app) as client:
        with client.websocket_connect(
            "/api/assistant/v1/wake", headers={"origin": "http://testserver"}
        ) as socket:
            socket.receive_json()
            socket.send_bytes(data)
            with pytest.raises(WebSocketDisconnect):
                socket.receive_json()
    assert workers[0].killed


def test_wake_disconnect_cleans_up_and_second_session_is_rejected(monkeypatch):
    app, workers = setup(monkeypatch)
    with TestClient(app) as client:
        with client.websocket_connect(
            "/api/assistant/v1/wake", headers={"origin": "http://testserver"}
        ) as socket:
            socket.receive_json()
            with pytest.raises(WebSocketDisconnect):
                with client.websocket_connect(
                    "/api/assistant/v1/wake", headers={"origin": "http://testserver"}
                ):
                    pass
    assert len(workers) == 1
    assert workers[0].killed
    assert not app.state.voice._wake_lock.locked()
