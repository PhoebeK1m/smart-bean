import asyncio
import errno
import logging
import os

import tinytuya

from app.devices.base import SmartDevice
from app.devices.tuya_discovery import RecoveryError
from app.devices.tuya_resolver import TuyaDeviceResolver
from app.schemas import DeviceState

logger = logging.getLogger("bean.devices.tuya")

RECONNECT_GUIDANCE = (
    "Unable to reconnect. Check power and Wi-Fi. On macOS, check System Settings "
    "→ Privacy & Security → Local Network for the app running Bean."
)


def error_code(result) -> str | None:
    if isinstance(result, dict) and "Error" in result:
        return str(result.get("Err", "unknown"))
    return None


class TuyaDevice(SmartDevice):
    """Direct LAN control; local keys are injected by with-secrets at startup."""

    def __init__(
        self,
        id: str,
        name: str,
        capabilities: list[str],
        dev_id: str,
        address: str,
        local_key_env: str,
        version: float = 3.3,
        switch_dps: int = 1,
        room: str | None = None,
        resolver: TuyaDeviceResolver | None = None,
    ):
        super().__init__(id, name, capabilities, room)
        self._switch_dps = switch_dps
        self._lock = asyncio.Lock()
        self._device = None
        self._resolver = resolver
        self._error: str | None = None
        key = os.environ.get(local_key_env)
        if not key:
            self._error = (
                "Device key missing. Restart Bean with its encrypted Tuya keys."
            )
            logger.warning(
                "Missing %s for %s; start Bean with with-secrets", local_key_env, id
            )
            return
        self._device = tinytuya.OutletDevice(dev_id, address, key, version=version)
        self._device.set_socketTimeout(3)
        self._device.set_socketRetryLimit(1)
        self._device.set_socketRetryDelay(0)

    def _state(self, on: bool | None) -> DeviceState:
        return DeviceState(
            id=self.id,
            name=self.name,
            type="tuya",
            capabilities=self.capabilities,
            room=self.room,
            online=on is not None,
            on=on,
            error=self._error if on is None else None,
        )

    async def _invoke(self, method: str, *args):
        # Keep the per-device lock until the socket worker finishes, even when
        # cancelled. Otherwise another command could use the same socket.
        task = asyncio.create_task(
            asyncio.to_thread(getattr(self._device, method), *args)
        )
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            await asyncio.gather(task, return_exceptions=True)
            raise
        except OSError as exc:
            if exc.errno in {errno.EACCES, errno.EPERM}:
                return {"Error": True, "Err": "permission_denied"}
            if isinstance(exc, (TimeoutError, ConnectionError)) or exc.errno in {
                errno.EHOSTUNREACH,
                errno.ENETUNREACH,
                errno.ECONNREFUSED,
                errno.ECONNRESET,
                errno.ETIMEDOUT,
            }:
                return {"Error": True, "Err": "901"}
            return {"Error": True, "Err": "unknown"}
        except Exception:
            return {"Error": True, "Err": "unknown"}

    async def _call(self, method: str, *args) -> dict | None:
        if self._device is None:
            return None
        async with self._lock:
            result = await self._invoke(method, *args)
            code = error_code(result)
            if code is not None:
                logger.warning(
                    "event=connection_failed device=%s operation=%s code=%s",
                    self.id,
                    method,
                    code
                    if code in {"901", "902", "905", "914", "permission_denied"}
                    else "unknown",
                )
            if code in {"901", "902", "905"} and self._resolver is not None:
                self._resolver.invalidate()
                try:
                    address = await self._resolver.rediscover()
                    self._device.close()
                    self._device.address = address
                    # Reconcile an ambiguous state-setting failure before retry.
                    # Never replay a toggle; this adapter sends explicit booleans.
                    if method == "set_status":
                        current = await self._invoke("status")
                        dps = (
                            current.get("dps", {})
                            if isinstance(current, dict) and error_code(current) is None
                            else {}
                        )
                        if isinstance(dps, dict) and dps.get(str(args[1])) is args[0]:
                            result = current
                        elif isinstance(dps, dict) and isinstance(
                            dps.get(str(args[1])), bool
                        ):
                            logger.info(
                                "event=operation_retried device=%s operation=%s",
                                self.id,
                                method,
                            )
                            result = await self._invoke(method, *args)
                        else:
                            result = {"Error": True, "Err": "state_unknown"}
                    elif method == "status":
                        logger.info(
                            "event=operation_retried device=%s operation=%s",
                            self.id,
                            method,
                        )
                        result = await self._invoke(method, *args)
                    code = error_code(result)
                except RecoveryError as exc:
                    self._error = f"{RECONNECT_GUIDANCE} (Recovery: {exc.code})"
                    return None
                except Exception:
                    self._error = RECONNECT_GUIDANCE
                    return None
            if isinstance(result, dict) and "Error" not in result:
                self._error = None
                return result
            self._error = (
                RECONNECT_GUIDANCE
                if code in {"901", "902", "905", "permission_denied"}
                else "Device rejected the request. Check its local key, protocol version, and power datapoint."
            )
            return None

    async def get_state(self) -> DeviceState:
        payload = await self._call("status")
        dps = payload.get("dps", {}) if payload is not None else {}
        on = dps.get(str(self._switch_dps)) if isinstance(dps, dict) else None
        if payload is not None and not isinstance(on, bool):
            self._error = "Device responded without the configured power datapoint. Check its configuration."
            if isinstance(dps, dict):
                candidates = sorted(
                    int(key)
                    for key, value in dps.items()
                    if isinstance(key, str)
                    and key.isascii()
                    and key.isdecimal()
                    and 1 <= int(key) <= 255
                    and isinstance(value, bool)
                )
                if candidates:
                    self._error += (
                        " Boolean datapoints reported: "
                        + ", ".join(str(key) for key in candidates[:10])
                        + ". Verify your model's power datapoint, then edit it in Bean."
                    )
        return self._state(on if isinstance(on, bool) else None)

    async def _set(self, on: bool) -> DeviceState:
        payload = await self._call("set_status", on, self._switch_dps)
        return self._state(on if payload is not None else None)

    async def turn_on(self) -> DeviceState:
        return await self._set(True)

    async def turn_off(self) -> DeviceState:
        return await self._set(False)

    async def toggle(self) -> DeviceState:
        state = await self.get_state()
        if not state.online:
            return state
        return await self._set(not state.on)
