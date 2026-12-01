"""Browser-driven discovery; credentials stay in encrypted files/process memory."""

import asyncio
import importlib.util
import json
import sys
from pathlib import Path

from app.config import REPO_ROOT, SECRETS_DIR
from app.devices.onboarding import CATALOG_PATH, load_catalog


async def load_encrypted_keys(path: Path, names: set[str]) -> dict[str, str]:
    """Use the normal secret consumer wrapper without plaintext temporary files."""
    process = await asyncio.create_subprocess_exec(
        "with-secrets",
        str(path),
        "--",
        sys.executable,
        "-c",
        "import json, os, sys; "
        "names=json.load(sys.stdin); "
        "print(json.dumps({k: os.environ[k] for k in names if os.environ.get(k)}))",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        cwd=REPO_ROOT,
    )
    try:
        output, _ = await asyncio.wait_for(
            process.communicate(json.dumps(sorted(names)).encode()), 25
        )
        if process.returncode:
            raise ValueError("Could not load encrypted device keys")
        keys = json.loads(output)
        if (
            not isinstance(keys, dict)
            or set(keys) != names
            or not all(isinstance(value, str) and value for value in keys.values())
        ):
            raise ValueError("Discovered device keys are missing")
        return keys
    finally:
        if process.returncode is None:
            process.kill()
        await process.wait()


class DeviceSetupService:
    def __init__(
        self,
        manager,
        *,
        catalog_path: Path = CATALOG_PATH,
        keys_path: Path = SECRETS_DIR / "tuya.env",
    ):
        self.manager = manager
        self.catalog_path = catalog_path
        self.keys_path = keys_path
        self.status = {"status": "idle"}
        self._task: asyncio.Task | None = None
        self._import_lock = asyncio.Lock()

    @property
    def busy(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self, user_code: str, age: str | None) -> None:
        if self.busy or self._import_lock.locked():
            raise ValueError("Discovery is already running")
        if importlib.util.find_spec("tuya_local_bridge") is None:
            raise ValueError(
                "Install discovery support on the Bean computer with uv sync --extra discovery"
            )
        self.status = {"status": "starting"}
        self._task = asyncio.create_task(self._run(user_code, age))

    async def import_results(self) -> int:
        if self.busy:
            raise ValueError("Wait for discovery to finish before reloading results")
        return await self._import_results()

    async def _import_results(self) -> int:
        async with self._import_lock:
            catalog = load_catalog(self.catalog_path)
            if catalog is None or not catalog.devices:
                return 0
            keys = await load_encrypted_keys(
                self.keys_path, {device.local_key_env for device in catalog.devices}
            )
            await self.manager.import_discovered(
                [device.model_dump() for device in catalog.devices], keys=keys
            )
            return len(catalog.devices)

    async def _run(self, user_code: str, age: str | None) -> None:
        process = None
        try:
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "scripts.discover_tuya",
                "--ui",
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                # Upstream logs may contain login tokens or supplied secrets.
                stderr=asyncio.subprocess.DEVNULL,
                cwd=REPO_ROOT,
                limit=256_000,
            )
            async with asyncio.timeout(300):
                process.stdin.write(
                    json.dumps({"user_code": user_code, "age": age}).encode() + b"\n"
                )
                await process.stdin.drain()
                process.stdin.close()
                terminal = None
                async for line in process.stdout:
                    event = json.loads(line)
                    stage = event.get("status")
                    if stage == "waiting":
                        self.status = {"status": stage, "qr": event["qr"]}
                    elif stage == "scanning":
                        self.status = {"status": stage}
                    elif stage in {"complete", "empty"}:
                        terminal = stage
                if await process.wait() or terminal is None:
                    raise ValueError("Discovery worker failed")
            if terminal == "complete":
                self.status = {"status": "saving"}
                count = await self._import_results()
                self.status = {"status": "complete", "count": count}
            else:
                self.status = {"status": "empty"}
        except asyncio.CancelledError:
            self.status = {"status": "cancelled"}
            raise
        except TimeoutError:
            self.status = {
                "status": "error",
                "message": "Discovery timed out. Generate a new QR code and try again.",
            }
        except Exception:
            self.status = {
                "status": "error",
                "message": "Discovery failed. Check the Smart Life User Code, SOPS/age and with-secrets setup, and local network, then retry or reload saved results.",
            }
        finally:
            if process is not None:
                if process.returncode is None:
                    process.kill()
                await process.wait()

    async def close(self) -> None:
        if self.busy:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
