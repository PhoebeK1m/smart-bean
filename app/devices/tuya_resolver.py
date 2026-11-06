"""Authenticate paired-device addresses before caching or persisting them."""

import asyncio
import logging
import os
import time
from collections.abc import Awaitable, Callable

import tinytuya

from app.devices.tuya_discovery import RecoveryError, TuyaLanDiscovery

logger = logging.getLogger("bean.devices.tuya.resolver")
PersistAddress = Callable[[str, str], Awaitable[None]]


class TuyaDeviceResolver:
    def __init__(
        self,
        dev_id: str,
        address: str,
        local_key_env: str,
        version: float,
        discovery: TuyaLanDiscovery,
        persist: PersistAddress | None = None,
        cooldown: float = 30,
    ):
        self.dev_id = dev_id
        self.address = address
        self.local_key_env = local_key_env
        self.version = version
        self.discovery = discovery
        self.persist = persist
        self.cooldown = cooldown
        self.last_verified: float | None = None
        self._lock = asyncio.Lock()
        self._retry_after = 0.0
        self._last_error: str | None = None
        self._closed = False

    def invalidate(self) -> None:
        self.last_verified = None

    def close(self) -> None:
        self._closed = True
        self.invalidate()

    def _verify(self, address: str) -> bool:
        key = os.environ.get(self.local_key_env)
        if not key:
            return False
        device = tinytuya.OutletDevice(self.dev_id, address, key, version=self.version)
        device.set_socketTimeout(2)
        device.set_socketRetryLimit(1)
        device.set_socketRetryDelay(0)
        try:
            result = device.status()
            return (
                isinstance(result, dict)
                and "Error" not in result
                and isinstance(result.get("dps"), dict)
                and bool(result["dps"])
            )
        except Exception:
            return False
        finally:
            device.close()

    async def _verified(self, address: str) -> bool:
        try:
            result = await asyncio.wait_for(asyncio.to_thread(self._verify, address), 8)
        except Exception:
            result = False
        logger.info(
            "event=candidate_verified device=%s address=%s success=%s",
            self.dev_id,
            address,
            result,
        )
        return result

    async def rediscover(self) -> str:
        async with self._lock:
            if self._closed:
                raise RecoveryError("removed")
            if time.monotonic() < self._retry_after:
                if self.last_verified is not None:
                    return self.address
                raise RecoveryError(self._last_error or "cooldown")
            self.invalidate()
            try:
                candidates = await self.discovery.discover()
                addresses = sorted(
                    {
                        candidate["address"]
                        for candidate in candidates
                        if candidate["dev_id"] == self.dev_id
                    }
                )
                if not addresses:
                    raise RecoveryError("not_found")
                # Bound work even under a flood of forged advertisements.
                if len(addresses) > 4:
                    raise RecoveryError("ambiguous_identity")
                logger.info(
                    "event=identity_matched device=%s count=%s",
                    self.dev_id,
                    len(addresses),
                )
                verified = await asyncio.gather(
                    *(self._verified(address) for address in addresses)
                )
                matches = [
                    address for address, valid in zip(addresses, verified) if valid
                ]
                if not matches:
                    raise RecoveryError("verification_failed")
                if len(matches) != 1:
                    raise RecoveryError("ambiguous_identity")
                if self._closed:
                    raise RecoveryError("removed")
                address = matches[0]
                if address != self.address and self.persist is not None:
                    try:
                        await self.persist(self.address, address)
                    except RecoveryError:
                        raise
                    except Exception:
                        raise RecoveryError("persistence_failed") from None
                if self._closed:
                    raise RecoveryError("removed")
                self.address = address
                self.last_verified = time.monotonic()
                self._last_error = None
                return address
            except RecoveryError as exc:
                self._last_error = exc.code
                logger.warning(
                    "event=recovery_failed device=%s reason=%s", self.dev_id, exc.code
                )
                raise
            finally:
                self._retry_after = time.monotonic() + self.cooldown
