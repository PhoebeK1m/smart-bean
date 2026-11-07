"""Optional speech workers. No microphone, model imports or downloads at startup."""

import asyncio
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import wave

from app.config import REPO_ROOT, Settings

MAX_AUDIO_BYTES = 2_000_000
MAX_RECORD_SECONDS = 15
MAX_SPEECH_CHARS = 1200


class VoiceError(Exception):
    def __init__(self, detail: str, status_code: int = 503):
        super().__init__(detail)
        self.status_code = status_code


def validate_audio(data: bytes) -> None:
    """Accept bounded uncompressed mono PCM only, before launching a decoder."""
    try:
        if len(data) > MAX_AUDIO_BYTES:
            raise ValueError
        with wave.open(io.BytesIO(data), "rb") as audio:
            frames = audio.getnframes()
            rate = audio.getframerate()
            if (
                audio.getnchannels() != 1
                or audio.getsampwidth() != 2
                or not 8000 <= rate <= 48000
                or not rate // 4 <= frames <= rate * MAX_RECORD_SECONDS
                or len(audio.readframes(frames)) != frames * 2
            ):
                raise ValueError
    except (wave.Error, EOFError, ValueError):
        raise VoiceError(
            "Use a 0.25–15 second mono 16-bit PCM WAV recording.", 422
        ) from None


class VoiceService:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._lock = asyncio.Lock()
        self._wake_lock = asyncio.Lock()

    def availability(self) -> dict:
        enabled = self.settings.bean_voice_enabled
        stt = Path(self.settings.bean_stt_model)
        tts = Path(self.settings.bean_tts_model)
        return {
            "enabled": enabled,
            "stt": bool(
                enabled
                and importlib.util.find_spec("faster_whisper")
                and all(
                    (stt / name).is_file()
                    for name in ("model.bin", "config.json", "tokenizer.json")
                )
            ),
            "tts": bool(
                enabled
                and importlib.util.find_spec("piper")
                and tts.is_file()
                and Path(str(tts) + ".json").is_file()
            ),
            "max_seconds": MAX_RECORD_SECONDS,
            "wake": bool(
                enabled
                and importlib.util.find_spec("vosk")
                and (Path(self.settings.bean_wake_model) / "am" / "final.mdl").is_file()
                and (
                    Path(self.settings.bean_wake_model) / "conf" / "model.conf"
                ).is_file()
            ),
        }

    async def _run(self, operation: str, data: bytes) -> bytes:
        if not self.availability()[operation]:
            raise VoiceError(
                "Local speech is unavailable. Check voice packages and model files; text still works."
            )
        if self._lock.locked():
            raise VoiceError("Speech is busy; try again when it finishes.", 409)
        async with self._lock:
            model = (
                self.settings.bean_stt_model
                if operation == "stt"
                else self.settings.bean_tts_model
            )
            env = {
                **os.environ,
                "HF_HUB_OFFLINE": "1",
                "HF_HUB_DISABLE_TELEMETRY": "1",
                "OMP_NUM_THREADS": "2",
                "OPENBLAS_NUM_THREADS": "2",
            }
            process = None
            try:
                async with asyncio.timeout(self.settings.bean_voice_timeout):
                    process = await asyncio.create_subprocess_exec(
                        sys.executable,
                        "-m",
                        "app.assistant.voice_worker",
                        operation,
                        str(Path(model).resolve()),
                        "--pitch",
                        str(self.settings.bean_tts_pitch_semitones),
                        "--speed",
                        str(self.settings.bean_tts_speed),
                        cwd=REPO_ROOT,
                        env=env,
                        stdin=asyncio.subprocess.PIPE,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.DEVNULL,
                    )
                    output, _ = await process.communicate(data)
                if process.returncode or not output or len(output) > 12_000_000:
                    raise VoiceError("Local speech failed; you can still use text.")
                return output
            except TimeoutError:
                raise VoiceError(
                    "Local speech timed out; you can still use text.", 504
                ) from None
            except OSError:
                raise VoiceError(
                    "Local speech could not start; you can still use text."
                ) from None
            finally:
                if process is not None and process.returncode is None:
                    try:
                        process.kill()
                    except ProcessLookupError:
                        pass
                    await process.communicate()

    async def transcribe(self, data: bytes) -> str:
        validate_audio(data)
        output = await self._run("stt", data)
        try:
            text = json.loads(output)["text"].strip()
            if not isinstance(text, str) or len(text) > 500:
                raise ValueError
        except (ValueError, KeyError, AttributeError, TypeError):
            raise VoiceError("Speech recognition returned an invalid result.") from None
        if not text:
            raise VoiceError(
                "I didn't hear speech. Try again or type your request.", 422
            )
        return text

    async def synthesize(self, text: str) -> bytes:
        if not text.strip() or len(text) > MAX_SPEECH_CHARS:
            raise VoiceError("Speech text must be 1–1200 characters.", 422)
        return await self._run("tts", text.encode("utf-8"))
