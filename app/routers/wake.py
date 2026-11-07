"""Browser-only local wake stream with one bounded worker at a time."""

import asyncio
import os
from pathlib import Path
import sys
import time
from urllib.parse import urlsplit

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from anyio import CancelScope

from app.config import REPO_ROOT

router = APIRouter(prefix="/api/assistant/v1", tags=["assistant"])


def same_origin(websocket):
    origin = urlsplit(websocket.headers.get("origin", ""))
    scheme = "https" if websocket.url.scheme == "wss" else "http"
    return (origin.scheme, origin.netloc) == (scheme, websocket.url.netloc)


@router.websocket("/wake")
async def wake(websocket: WebSocket):
    voice = getattr(websocket.app.state, "voice", None)
    if (
        not same_origin(websocket)
        or not getattr(websocket.app.state, "assistant", None)
        or voice is None
        or not voice.availability().get("wake")
    ):
        await websocket.close(code=1008)
        return
    if voice._wake_lock.locked():
        await websocket.close(code=1013)
        return
    async with voice._wake_lock:
        await websocket.accept()
        process = None
        tasks = []
        try:
            async with asyncio.timeout(1800):
                process = await asyncio.create_subprocess_exec(
                    sys.executable,
                    "-m",
                    "app.assistant.wake_worker",
                    str(Path(voice.settings.bean_wake_model).resolve()),
                    cwd=REPO_ROOT,
                    env={
                        **os.environ,
                        "OMP_NUM_THREADS": "1",
                        "OPENBLAS_NUM_THREADS": "1",
                    },
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                ready = await asyncio.wait_for(process.stdout.readline(), 15)
                if ready.strip() != b'{"event":"ready"}':
                    raise ValueError("Wake unavailable")
                await websocket.send_json({"event": "ready"})

                async def receive():
                    allowance, last = 96000.0, time.monotonic()
                    while True:
                        data = await asyncio.wait_for(websocket.receive_bytes(), 30)
                        now = time.monotonic()
                        allowance = min(96000, allowance + (now - last) * 32000)
                        last = now
                        if (
                            not data
                            or len(data) > 4096
                            or len(data) % 2
                            or len(data) > allowance
                        ):
                            raise ValueError("Invalid PCM stream")
                        allowance -= len(data)
                        process.stdin.write(data)
                        await asyncio.wait_for(process.stdin.drain(), 2)

                async def detect():
                    event = await process.stdout.readline()
                    if event.strip() != b'{"event":"wake"}':
                        raise ValueError("Wake unavailable")
                    await websocket.send_json({"event": "wake"})

                tasks = [asyncio.create_task(receive()), asyncio.create_task(detect())]
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
        except asyncio.CancelledError:
            # A cancelled connection has no response to deliver; cleanup below
            # must still run even under ASGI's level-triggered cancellation.
            pass
        except (
            WebSocketDisconnect,
            TimeoutError,
            ValueError,
            OSError,
            RuntimeError,
            KeyError,
        ):
            # No audio, recognizer output, or exception details in logs.
            pass
        finally:
            for task in tasks:
                task.cancel()
            if process is not None and process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
            with CancelScope(shield=True):
                await asyncio.gather(*tasks, return_exceptions=True)
                if process is not None:
                    await process.communicate()
                try:
                    await websocket.close()
                except (RuntimeError, WebSocketDisconnect):
                    pass
