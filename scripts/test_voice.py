"""Local synthetic speech round-trip; never opens a microphone or controls devices."""

import asyncio
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.assistant.voice import VoiceService  # noqa: E402
from app.config import Settings  # noqa: E402


async def main() -> None:
    service = VoiceService(Settings(bean_voice_enabled=True))
    started = time.perf_counter()
    audio = await service.synthesize("What time is it?")
    synthesized = time.perf_counter()
    text = await service.transcribe(audio)
    print(f"Synthesis (cold worker): {synthesized - started:.2f}s")
    print(f"Recognition (cold worker): {time.perf_counter() - synthesized:.2f}s")
    print(f"Recognized synthetic test: {text}")
    print(
        "No microphone, speaker, or device action was used. Test real speech in Bean next."
    )


if __name__ == "__main__":
    asyncio.run(main())
