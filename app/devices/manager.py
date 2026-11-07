import asyncio
import json
import logging
from pathlib import Path

from app.config import DEVICES_CONFIG_PATH, DEVICES_EXAMPLE_CONFIG_PATH, settings
from app.devices.base import SmartDevice
from app.devices.mock import MockDevice
from app.devices.tuya import TuyaDevice
from app.devices.tuya_discovery import RecoveryError, TuyaLanDiscovery
from app.devices.tuya_resolver import TuyaDeviceResolver
from app.schemas import DeviceState

logger = logging.getLogger("bean.devices.manager")


def _build_device(
    entry: dict, resolver: TuyaDeviceResolver | None = None
) -> SmartDevice | None:
    if entry.get("disabled"):
        return None
    device_type = entry["type"]
    if device_type == "mock":
        return MockDevice(
            id=entry["id"],
            name=entry["name"],
            capabilities=entry.get("capabilities", ["switch"]),
            initial_on=entry.get("initial_on", False),
            simulate_offline=entry.get("simulate_offline", False),
            room=entry.get("room"),
        )
    if device_type == "tuya":
        return TuyaDevice(
            id=entry["id"],
            name=entry["name"],
            capabilities=entry.get("capabilities", ["switch"]),
            dev_id=entry["dev_id"],
            address=entry["address"],
            local_key_env=entry["local_key_env"],
            version=entry.get("version", 3.3),
            switch_dps=entry.get("switch_dps", 1),
            room=entry.get("room"),
            resolver=resolver,
        )
    logger.warning(
        "unknown device type %r for %r, skipping", device_type, entry.get("id")
    )
    return None


def load_device_configs(path: Path | None = None) -> list[dict]:
    if path is None:
        path = (
            DEVICES_CONFIG_PATH
            if DEVICES_CONFIG_PATH.exists()
            else DEVICES_EXAMPLE_CONFIG_PATH
        )
    entries = json.loads(path.read_text())
    return [e for e in entries if "id" in e]


def save_device_configs(entries: list[dict], path: Path | None = None) -> None:
    if path is None:
        path = DEVICES_CONFIG_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(entries, indent=2))
    tmp_path.replace(path)


class DeviceManager:
    def __init__(self, configs: list[dict] | None = None):
        if configs is None:
            configs = load_device_configs()
        self._configs: list[dict] = list(configs)
        self._devices: dict[str, SmartDevice] = {}
        self._config_lock = asyncio.Lock()
        self._discovery = TuyaLanDiscovery(
            settings.bean_tuya_discovery_timeout, settings.bean_tuya_recovery_cooldown
        )
        self._resolvers: dict[str, TuyaDeviceResolver] = {}
        for entry in configs:
            device = self._make_device(entry)
            if device is not None:
                self._devices[device.id] = device
        self._state_cache: dict[str, DeviceState] = {}
        self._locks: dict[str, asyncio.Lock] = {
            d_id: asyncio.Lock() for d_id in self._devices
        }
        self._poll_task: asyncio.Task | None = None

    def _make_device(self, entry: dict, *, register: bool = True) -> SmartDevice | None:
        resolver = None
        if entry.get("type") == "tuya" and not entry.get("disabled"):

            async def persist(old: str, new: str) -> None:
                async with self._config_lock:
                    if self._devices.get(entry["id"]) is not device:
                        raise RecoveryError("removed")
                    # Read the latest file so external edits are not overwritten.
                    entries = (
                        json.loads(DEVICES_CONFIG_PATH.read_text())
                        if DEVICES_CONFIG_PATH.exists()
                        else self._configs
                    )
                    matches = [e for e in entries if e.get("id") == entry["id"]]
                    if len(matches) != 1:
                        raise RecoveryError("configuration_changed")
                    current = matches[0]
                    fields = ("dev_id", "local_key_env", "version", "type")
                    if current.get("address") != old or any(
                        current.get(field) != entry.get(field) for field in fields
                    ):
                        raise RecoveryError("configuration_changed")
                    updated = [
                        dict(e, address=new) if e is current else e for e in entries
                    ]
                    save_device_configs(updated)
                    self._configs = updated
                    logger.info(
                        "event=device_address_updated device=%s old=%s new=%s",
                        entry["id"],
                        old,
                        new,
                    )

            resolver = TuyaDeviceResolver(
                entry["dev_id"],
                entry["address"],
                entry["local_key_env"],
                entry.get("version", 3.3),
                self._discovery,
                persist,
                cooldown=settings.bean_tuya_recovery_cooldown,
            )
            if register:
                self._resolvers[entry["id"]] = resolver
        device = _build_device(entry, resolver)
        return device

    async def refresh_all(self) -> None:
        if not self._devices:
            return
        devices = list(self._devices.values())
        results = await asyncio.gather(
            *(device.get_state() for device in devices),
            return_exceptions=True,
        )
        for device, result in zip(devices, results):
            if self._devices.get(device.id) is not device:
                continue
            if isinstance(result, Exception):
                logger.warning(
                    "failed to refresh device %s (%s)", device.id, type(result).__name__
                )
                continue
            self._state_cache[device.id] = result

    async def start_polling(self, interval_seconds: int) -> None:
        await self.refresh_all()

        async def _loop():
            while True:
                await asyncio.sleep(interval_seconds)
                await self.refresh_all()

        self._poll_task = asyncio.create_task(_loop())

    async def stop_polling(self) -> None:
        for resolver in self._resolvers.values():
            resolver.close()
        if self._poll_task is not None:
            self._poll_task.cancel()
            try:
                await self._poll_task
            except asyncio.CancelledError:
                pass
        await self._discovery.close()

    def list_states(self) -> list[DeviceState]:
        return [
            self._state_cache[d_id]
            for d_id in self._devices
            if d_id in self._state_cache
        ]

    def get_state(self, device_id: str) -> DeviceState | None:
        return self._state_cache.get(device_id)

    async def refresh_device(self, device_id: str) -> DeviceState:
        """Read one device through the same locking and cache as touchscreen control."""
        async with self._locks[device_id]:
            device = self._devices[device_id]
            state = await device.get_state()
            if self._devices.get(device_id) is device:
                self._state_cache[device_id] = state
            return state

    def has_device(self, device_id: str) -> bool:
        return device_id in self._devices

    def get_config(self, device_id: str) -> dict:
        if device_id not in self._devices:
            raise KeyError(device_id)
        return dict(
            next(entry for entry in self._configs if entry.get("id") == device_id)
        )

    async def update_device(self, device_id: str, changes: dict) -> DeviceState:
        lock = self._locks[device_id]
        async with lock:
            async with self._config_lock:
                if self._locks.get(device_id) is not lock:
                    raise KeyError(device_id)
                entry = self.get_config(device_id)
                if entry["type"] == "mock" and changes.keys() - {"name", "room"}:
                    raise ValueError(
                        "Only name and room can be edited for an existing mock device"
                    )
                entry.update(changes)
                runtime_entry = entry
                prior_state = self._state_cache.get(device_id)
                if (
                    entry["type"] == "mock"
                    and prior_state is not None
                    and prior_state.on is not None
                ):
                    runtime_entry = dict(entry, initial_on=prior_state.on)
                device = self._make_device(runtime_entry, register=False)
                if device is None:
                    raise ValueError("Unsupported device configuration")
                updated = [
                    entry if old.get("id") == device_id else old
                    for old in self._configs
                ]
                # Publish only after the atomic save succeeds. An old recovery
                # callback checks object identity and cannot overwrite this edit.
                save_device_configs(updated)
                old_resolver = self._resolvers.pop(device_id, None)
                if old_resolver is not None:
                    old_resolver.close()
                if isinstance(device, TuyaDevice) and device._resolver is not None:
                    self._resolvers[device_id] = device._resolver
                self._devices[device_id] = device
                self._configs = updated
                self._state_cache.pop(device_id, None)
            state = await device.get_state()
            if self._devices.get(device_id) is device:
                self._state_cache[device_id] = state
            return state

    async def command(self, device_id: str, action: str) -> DeviceState:
        lock = self._locks[device_id]
        async with lock:
            device = self._devices[device_id]
            if action == "on":
                state = await device.turn_on()
            elif action == "off":
                state = await device.turn_off()
            else:
                state = await device.toggle()
            if self._devices.get(device_id) is device:
                self._state_cache[device_id] = state
            return state

    def _unique_id(self, base: str) -> str:
        if base not in self._devices:
            return base
        i = 2
        while f"{base}-{i}" in self._devices:
            i += 1
        return f"{base}-{i}"

    async def add_device(self, entry: dict) -> DeviceState:
        entry = dict(entry)
        async with self._config_lock:
            entry["id"] = self._unique_id(entry["id"])
            device = self._make_device(entry)
            if device is None:
                raise ValueError(
                    f"could not create a device of type {entry.get('type')!r}"
                )
            updated = [*self._configs, entry]
            save_device_configs(updated)
            self._devices[device.id] = device
            self._locks[device.id] = asyncio.Lock()
            self._configs = updated
        # Recovery may persist an address; never poll while holding config lock.
        state = await device.get_state()
        if self._devices.get(device.id) is device:
            self._state_cache[device.id] = state

        return state

    async def remove_device(self, device_id: str) -> None:
        if device_id not in self._devices:
            raise KeyError(device_id)

        async with self._config_lock:
            if device_id not in self._devices:
                raise KeyError(device_id)
            updated = [e for e in self._configs if e.get("id") != device_id]
            save_device_configs(updated)
            resolver = self._resolvers.pop(device_id, None)
            if resolver is not None:
                resolver.close()
            del self._devices[device_id]
            del self._locks[device_id]
            self._state_cache.pop(device_id, None)
            self._configs = updated

    def room_device_ids(self, room: str) -> list[str]:
        return [d.id for d in self._devices.values() if d.room == room]

    async def command_room(self, room: str, action: str) -> list[DeviceState]:
        device_ids = self.room_device_ids(room)
        if not device_ids:
            raise KeyError(room)

        if action == "toggle":
            states = (self._state_cache.get(d_id) for d_id in device_ids)
            online_states = [s for s in states if s is not None and s.online]
            all_on = bool(online_states) and all(s.on for s in online_states)
            action = "off" if all_on else "on"

        results = await asyncio.gather(
            *(self.command(d_id, action) for d_id in device_ids)
        )
        return list(results)
