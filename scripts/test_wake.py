"""Synthetic wake-word smoke test; no microphone, speakers, or device actions."""

import asyncio
import io
from pathlib import Path
import sys
import wave

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.assistant.voice import VoiceService  # noqa: E402
from app.config import REPO_ROOT, Settings  # noqa: E402


async def main():
    import av

    settings = Settings(
        bean_voice_enabled=True, bean_tts_speed=1.0, bean_tts_pitch_semitones=0
    )
    speech = await VoiceService(settings).synthesize("Hey Bean")
    with wave.open(io.BytesIO(speech), "rb") as audio:
        assert audio.getnchannels() == 1
    # The wake stream uses 16 kHz PCM, independent of the TTS sample rate.
    resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)
    parts = []
    with av.open(io.BytesIO(speech)) as container:
        for frame in container.decode(audio=0):
            parts.extend(
                result.to_ndarray().tobytes() for result in resampler.resample(frame)
            )
    parts.extend(result.to_ndarray().tobytes() for result in resampler.resample(None))
    data = b"\0" * 16000 + b"".join(parts) + b"\0" * 64000
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "app.assistant.wake_worker",
        str(settings.bean_wake_model),
        cwd=REPO_ROOT,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        output, _ = await asyncio.wait_for(process.communicate(data), 20)
        if b'"wake"' not in output:
            raise RuntimeError("Synthetic Hey Bean did not activate the detector")
        print(
            "Synthetic Hey Bean activated the local detector. No device actions were executed."
        )
    finally:
        if process.returncode is None:
            process.kill()
            await process.communicate()


if __name__ == "__main__":
    asyncio.run(main())
