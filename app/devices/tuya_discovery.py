"""Bounded LAN-only discovery, isolated so shutdown can stop UDP scanning."""

import asyncio
import ipaddress
import json
import logging
import sys
import time

from app.config import REPO_ROOT
from app.devices.tuya_broadcast import active_broadcast_targets, scan_lan

logger = logging.getLogger("bean.devices.tuya.discovery")


class RecoveryError(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def candidates_from_scan(results: dict) -> list[dict[str, str]]:
    candidates = set()
    for info in results.values():
        if not isinstance(info, dict):
            continue
        dev_id, address = info.get("gwId"), info.get("ip")
        if not isinstance(dev_id, str) or not dev_id or not isinstance(address, str):
            continue
        try:
            ip = ipaddress.IPv4Address(address)
        except ipaddress.AddressValueError:
            continue
        if (
            ip.is_loopback
            or ip.is_multicast
            or ip.is_unspecified
            or int(ip) == 0xFFFFFFFF
        ):
            continue
        candidates.add((dev_id, str(ip)))
    return [{"dev_id": dev_id, "address": ip} for dev_id, ip in sorted(candidates)]


def scan_once(seconds: float) -> list[dict[str, str]]:
    from tinytuya import scanner

    # A nonempty sentinel prevents TinyTuya from reading unrelated devices.json
    # files. No keys, polling, force-scan, snapshot writes, or early ID deduping.
    results = scan_lan(
        lambda timeout: scanner.devices(
            scantime=timeout,
            verbose=False,
            poll=False,
            forcescan=False,
            byID=False,
            show_timer=False,
            tuyadevices=[{"id": "", "key": "", "name": ""}],
        ),
        seconds,
    )
    return candidates_from_scan(results)


class TuyaLanDiscovery:
    def __init__(self, timeout: float = 10, cooldown: float = 30):
        self.timeout = timeout
        self.cooldown = cooldown
        self._task: asyncio.Task | None = None
        self._expires = 0.0
        self._waiters = 0
        self._closed = False

    async def discover(self) -> list[dict[str, str]]:
        if self._closed:
            raise RecoveryError("closed")
        if self._task is None or (
            self._task.done() and time.monotonic() >= self._expires
        ):
            self._task = asyncio.create_task(self._scan())
            self._task.add_done_callback(self._scan_finished)
        task = self._task
        self._waiters += 1
        try:
            return await asyncio.shield(task)
        finally:
            self._waiters -= 1
            if not task.done() and not self._waiters:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                if self._task is task:
                    self._task = None

    def _scan_finished(self, task: asyncio.Task) -> None:
        self._expires = time.monotonic() + self.cooldown

    async def _scan(self) -> list[dict[str, str]]:
        logger.info("event=rediscovery_started")
        for target in active_broadcast_targets():
            logger.info(
                "event=discovery_interface interface=%s source=%s broadcast=%s",
                target.interface,
                target.source_ip,
                target.broadcast,
            )
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "app.devices.tuya_discovery",
            str(self.timeout),
            cwd=REPO_ROOT,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            try:
                output, _ = await asyncio.wait_for(
                    process.communicate(), self.timeout + 2
                )
            except TimeoutError:
                raise RecoveryError("discovery_timeout") from None
            if process.returncode:
                raise RecoveryError(
                    "permission_denied"
                    if process.returncode == 2
                    else "discovery_failed"
                )
            try:
                result = json.loads(output)
                if not isinstance(result, list):
                    raise ValueError
                # Validate the worker boundary, retaining only nonsecret fields.
                candidates = candidates_from_scan(
                    {
                        str(i): {"gwId": item["dev_id"], "ip": item["address"]}
                        for i, item in enumerate(result)
                    }
                )
            except (ValueError, TypeError, KeyError):
                raise RecoveryError("discovery_failed") from None
            logger.info("event=candidates_discovered count=%s", len(candidates))
            return candidates
        finally:
            if process.returncode is None:
                process.kill()
            await process.wait()

    async def close(self) -> None:
        self._closed = True
        if self._task is not None:
            if not self._task.done():
                self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)


if __name__ == "__main__":
    try:
        print(json.dumps(scan_once(float(sys.argv[1]))))
    except PermissionError:
        sys.exit(2)
    except Exception:
        # Never relay scanner payloads or library exception messages.
        sys.exit(1)
