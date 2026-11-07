import asyncio
import io
import json
from types import SimpleNamespace
import wave
import sys

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.assistant.voice import (
    VoiceError,
    VoiceService,
    validate_audio,
    MAX_AUDIO_BYTES,
)
from app.config import Settings
from app.routers.assistant import router
from app.assistant.voice_worker import write_speech


@pytest.mark.parametrize("pitch", [-3, 0, 3])
@pytest.mark.parametrize("speed", [1.0, 1.2, 1.5])
def test_voice_pitch_and_pace_compensation(monkeypatch, pitch, speed):
    monkeypatch.setitem(
        sys.modules, "piper.config", SimpleNamespace(SynthesisConfig=SimpleNamespace)
    )
    ratio = 2 ** (pitch / 12)
    calls = []

    def synthesize_wav(text, audio, syn_config, set_wav_format):
        calls.append((text, syn_config.length_scale, set_wav_format))
        audio.writeframes(b"\0\0" * round(22050 * syn_config.length_scale))

    voice = SimpleNamespace(
        config=SimpleNamespace(sample_rate=22050, length_scale=1.0),
        synthesize_wav=synthesize_wav,
    )
    with wave.open(
        io.BytesIO(write_speech(voice, "Hello", pitch, speed)), "rb"
    ) as audio:
        assert audio.getframerate() == round(22050 * ratio)
        assert audio.getnframes() / audio.getframerate() == pytest.approx(
            1 / speed, abs=0.0001
        )
        assert audio.getsampwidth() == 2
        assert audio.getnchannels() == 1
    assert calls == [("Hello", ratio / speed, False)]


@pytest.mark.parametrize("pitch", [-7, 7, float("nan"), float("inf")])
def test_voice_pitch_rejects_unbounded_values(monkeypatch, pitch):
    monkeypatch.setitem(
        sys.modules, "piper.config", SimpleNamespace(SynthesisConfig=SimpleNamespace)
    )
    with pytest.raises(ValueError, match="Pitch"):
        write_speech(None, "Hello", pitch)


@pytest.mark.parametrize("speed", [0, 3, float("nan"), float("inf")])
def test_voice_speed_rejects_unbounded_values(monkeypatch, speed):
    monkeypatch.setitem(
        sys.modules, "piper.config", SimpleNamespace(SynthesisConfig=SimpleNamespace)
    )
    with pytest.raises(ValueError, match="Speed"):
        write_speech(None, "Hello", -3, speed)


def wav(seconds=1, channels=1, rate=16000):
    output = io.BytesIO()
    with wave.open(output, "wb") as audio:
        audio.setnchannels(channels)
        audio.setsampwidth(2)
        audio.setframerate(rate)
        audio.writeframes(b"\0\0" * int(rate * seconds) * channels)
    return output.getvalue()


@pytest.mark.parametrize(
    "data",
    [b"garbage", wav(0.1), wav(16), wav(channels=2), wav(rate=96000), wav()[:-2]],
)
def test_audio_rejects_malformed_or_unbounded(data):
    with pytest.raises(VoiceError):
        validate_audio(data)


def test_audio_accepts_bounded_pcm():
    validate_audio(wav())
    validate_audio(wav(15, rate=48000))


def test_optional_missing_dependencies_and_models(monkeypatch, tmp_path):
    settings = Settings(
        _env_file=None,
        bean_voice_enabled=True,
        bean_stt_model=tmp_path,
        bean_tts_model=tmp_path / "voice.onnx",
    )
    service = VoiceService(settings)
    monkeypatch.setattr("importlib.util.find_spec", lambda _: None)
    assert service.availability()["stt"] is False
    assert service.availability()["tts"] is False
    assert Settings(_env_file=None).bean_voice_enabled is False


@pytest.mark.asyncio
async def test_empty_or_invalid_transcript_never_becomes_command(monkeypatch):
    service = VoiceService(Settings(_env_file=None))
    for output in (
        b'{"text":""}',
        b'{"text":123}',
        b"{}",
        b"bad json",
        json.dumps({"text": "x" * 501}).encode(),
    ):

        async def run(*_):
            return output

        monkeypatch.setattr(service, "_run", run)
        with pytest.raises(VoiceError):
            await service.transcribe(wav())


class Worker:
    def __init__(self):
        self.returncode = None
        self.started = asyncio.Event()
        self.killed = False

    async def communicate(self, data=None):
        self.started.set()
        if self.killed:
            self.returncode = -9
            return b"", None
        await asyncio.Event().wait()

    def kill(self):
        self.killed = True


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel", [False, True])
async def test_worker_timeout_or_cancel_kills_child_and_releases_lock(
    monkeypatch, cancel
):
    settings = Settings(_env_file=None)
    settings.bean_voice_timeout = 0.02
    service = VoiceService(settings)
    monkeypatch.setattr(service, "availability", lambda: {"stt": True})
    worker = Worker()

    async def launch(*args, **kwargs):
        assert args[1:4] == ("-m", "app.assistant.voice_worker", "stt")
        assert kwargs["env"]["HF_HUB_OFFLINE"] == "1"
        return worker

    monkeypatch.setattr(asyncio, "create_subprocess_exec", launch)
    task = asyncio.create_task(service._run("stt", wav()))
    await worker.started.wait()
    with pytest.raises(VoiceError, match="busy"):
        await service._run("stt", wav())
    if cancel:
        task.cancel()
    with pytest.raises(asyncio.CancelledError if cancel else VoiceError):
        await task
    assert worker.killed
    assert not service._lock.locked()


def test_voice_routes_disabled_origin_bounds_and_auto_submission():
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)
    assert client.post("/api/assistant/v1/transcribe", content=wav()).status_code == 404
    assert (
        client.post("/api/assistant/v1/speak", json={"text": "Hello"}).status_code
        == 404
    )
    app.state.assistant = (
        object()
    )  # No respond method: transcription cannot invoke tools.
    calls = []

    async def transcribe(data):
        calls.append("stt")
        return "Turn off Smart Plug."

    async def synthesize(text):
        calls.append("tts")
        return wav()

    app.state.voice = SimpleNamespace(
        settings=SimpleNamespace(bean_voice_enabled=True),
        transcribe=transcribe,
        synthesize=synthesize,
        availability=lambda: {"enabled": True, "stt": True, "tts": True},
    )
    headers = {"Content-Type": "audio/wav"}
    assert (
        client.post(
            "/api/assistant/v1/transcribe",
            content=wav(),
            headers={**headers, "Origin": "https://evil.example"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/assistant/v1/speak",
            json={"text": "Hello"},
            headers={"Origin": "https://evil.example"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/assistant/v1/transcribe",
            content=b"x" * (MAX_AUDIO_BYTES + 1),
            headers=headers,
        ).status_code
        == 413
    )
    assert client.post("/api/assistant/v1/transcribe", content=wav()).status_code == 415
    assert calls == []
    result = client.post("/api/assistant/v1/transcribe", content=wav(), headers=headers)
    assert result.json() == {"text": "Turn off Smart Plug.", "confirm": False}
    assert result.headers["cache-control"] == "no-store"
    for payload in (
        {"text": " "},
        {"text": "x" * 1201},
        {"text": "Hello", "path": "/tmp/test"},
    ):
        assert client.post("/api/assistant/v1/speak", json=payload).status_code == 422
    result = client.post("/api/assistant/v1/speak", json={"text": "Hello"})
    assert result.content == wav()
    assert result.headers["content-type"] == "audio/wav"
    assert result.headers["cache-control"] == "no-store"
    assert calls == ["stt", "tts"]


def test_voice_errors_sanitized_and_text_survives():
    app = FastAPI()
    app.include_router(router)

    async def unavailable(_):
        raise VoiceError("Speech unavailable", 503)

    async def respond(_):
        return {"status": "ok", "text": "Text works"}

    app.state.assistant = SimpleNamespace(respond=respond)
    app.state.voice = SimpleNamespace(
        settings=SimpleNamespace(bean_voice_enabled=True), transcribe=unavailable
    )
    client = TestClient(app)
    result = client.post(
        "/api/assistant/v1/transcribe",
        content=wav(),
        headers={"Content-Type": "audio/wav"},
    )
    assert result.status_code == 503
    assert (
        client.post("/api/assistant/v1/message", json={"message": "Time"}).json()[
            "text"
        ]
        == "Text works"
    )
