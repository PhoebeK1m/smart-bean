import asyncio
import json
import logging
import os
from contextlib import AsyncExitStack
from pathlib import Path
from uuid import uuid4

from app.config import DEVICES_CONFIG_PATH, DEVICES_EXAMPLE_CONFIG_PATH, settings
from app.assistant.interpretation import Device, Registry
from app.devices.plans import PlanRunner
from app.devices.base import SmartDevice
from app.devices.mock import MockDevice
from app.devices.onboarding import merge_discovered_configs
from app.devices.scheduler import (
    CommandHandle,
    CommandRecord,
    CommandScheduler,
    DeviceOutcome,
)
from app.devices.tuya import TuyaDevice
from app.devices.tuya_discovery import RecoveryError, TuyaLanDiscovery
from app.devices.tuya_resolver import TuyaDeviceResolver
from app.schemas import Classification, DeviceState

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
    def __init__(
        self,
        configs: list[dict] | None = None,
        *,
        command_capacity: int = 256,
        command_timeout: float = 30,
        config_path: Path | None = None,
    ):
        if configs is None:
            configs = load_device_configs(config_path)
        self._config_path = config_path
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
        self.scheduler = CommandScheduler(command_capacity, command_timeout)
        self.plans = PlanRunner(self, capacity=command_capacity)
        self.epoch = uuid4().hex
        self.revision = 0

    def _publish(self, device: SmartDevice, state: DeviceState) -> DeviceState:
        if self._devices.get(device.id) is not device:
            raise KeyError(device.id)
        self.revision += 1
        config = next((e for e in self._configs if e["id"] == device.id), {})
        snapshot = state.model_copy(
            deep=True,
            update={
                "revision": self.revision,
                "epoch": self.epoch,
                "category": config.get("category"),
                "subtype": config.get("subtype"),
            },
        )
        self._state_cache[device.id] = snapshot
        return snapshot.model_copy(deep=True)

    def _unknown(self, device: SmartDevice, message: str) -> DeviceState:
        previous = self._state_cache.get(device.id)
        if previous is None:
            previous = DeviceState(
                id=device.id,
                name=device.name,
                type="tuya" if isinstance(device, TuyaDevice) else "mock",
                room=device.room,
                capabilities=device.capabilities,
                online=False,
            )
        return previous.model_copy(
            update={"online": False, "on": None, "error": message}
        )

    def _make_device(self, entry: dict, *, register: bool = True) -> SmartDevice | None:
        resolver = None
        if entry.get("type") == "tuya" and not entry.get("disabled"):

            async def persist(old: str, new: str) -> None:
                async with self._config_lock:
                    if self._devices.get(entry["id"]) is not device:
                        raise RecoveryError("removed")
                    # Read the latest file so external edits are not overwritten.
                    path = self._config_path or DEVICES_CONFIG_PATH
                    entries = (
                        json.loads(path.read_text()) if path.exists() else self._configs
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
                    save_device_configs(updated, self._config_path)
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
        async def refresh(device_id):
            try:
                await self.refresh_device(device_id)
            except KeyError:
                pass  # Removed/replaced while the observation was in flight.
            except Exception:
                logger.warning("failed to refresh device %s", device_id)

        # Each read publishes under its own lock, without a batch publication gap.
        await asyncio.gather(*(refresh(id) for id in list(self._devices)))

    async def start_polling(self, interval_seconds: int) -> None:
        await self.refresh_all()

        async def _loop():
            while True:
                await asyncio.sleep(interval_seconds)
                await self.refresh_all()

        self._poll_task = asyncio.create_task(_loop())

    async def stop_polling(self) -> None:
        if self._poll_task is not None:
            self._poll_task.cancel()
            try:
                await self._poll_task
            except asyncio.CancelledError:
                pass
        await self.plans.close()
        await self.scheduler.close()
        for resolver in self._resolvers.values():
            resolver.close()
        await self._discovery.close()

    def list_states(self) -> list[DeviceState]:
        return [
            self._state_cache[d_id].model_copy(deep=True)
            for d_id in self._devices
            if d_id in self._state_cache
        ]

    def get_state(self, device_id: str) -> DeviceState | None:
        state = self._state_cache.get(device_id)
        return state.model_copy(deep=True) if state is not None else None

    async def refresh_device(self, device_id: str) -> DeviceState:
        """Read one device through the same locking and cache as touchscreen control."""
        device, lock = self._devices[device_id], self._locks[device_id]
        async with lock:
            if self._devices.get(device_id) is not device:
                raise KeyError(device_id)
            state = await device.get_state()
            return self._publish(device, state)

    def has_device(self, device_id: str) -> bool:
        return device_id in self._devices

    def get_config(self, device_id: str) -> dict:
        if device_id not in self._devices:
            raise KeyError(device_id)
        return dict(
            next(entry for entry in self._configs if entry.get("id") == device_id)
        )

    def registry_snapshot(self) -> Registry:
        configs = {entry["id"]: entry for entry in self._configs}
        return Registry(
            Device(
                device.id,
                device.name,
                device.room,
                configs.get(device.id, {}).get("category"),
                configs.get(device.id, {}).get("subtype"),
                tuple(device.capabilities),
            )
            for device in self._devices.values()
        )

    def registry_token(self):
        return tuple(
            (device, id(self._devices[device.id]))
            for device in sorted(self.registry_snapshot().devices, key=lambda d: d.id)
        )

    def _check_unique_connection(
        self, entry: dict, exclude_id: str | None = None
    ) -> None:
        # Two Bean IDs for one physical device would bypass per-device ordering.
        if entry["type"] == "tuya" and any(
            other.get("type") == "tuya"
            and other.get("dev_id") == entry["dev_id"]
            and other.get("id") != exclude_id
            for other in self._configs
        ):
            raise ValueError(
                "This Tuya device is already configured. Edit its existing entry."
            )

    async def import_discovered(
        self, entries: list[dict], *, keys: dict[str, str]
    ) -> None:
        """Save discovery and replace adapters under their existing command locks."""
        physical_ids = {entry["dev_id"] for entry in entries}
        targets = {
            entry["id"]: self._locks[entry["id"]]
            for entry in self._configs
            if entry.get("type") == "tuya"
            and entry.get("dev_id") in physical_ids
            and entry["id"] in self._locks
        }
        async with AsyncExitStack() as stack:
            for device_id in sorted(targets):
                await stack.enter_async_context(targets[device_id])
            async with self._config_lock:
                # An add/remove/edit during lock acquisition must not bypass the
                # ownership of a newly installed adapter.
                current = {
                    entry["id"]: self._locks[entry["id"]]
                    for entry in self._configs
                    if entry.get("type") == "tuya"
                    and entry.get("dev_id") in physical_ids
                    and entry["id"] in self._locks
                }
                if current != targets:
                    raise ValueError("Devices changed during discovery; reload results")
                path = self._config_path or DEVICES_CONFIG_PATH
                configs = load_device_configs(path) if path.exists() else self._configs
                updated, imported = merge_discovered_configs(configs, entries)
                replacements = {}
                previous_keys = {name: os.environ.get(name) for name in keys}
                try:
                    # No suspension between key replacement, adapter creation and
                    # commit. On failure the old adapters keep their old keys.
                    os.environ.update(keys)
                    for entry in imported:
                        device_id = entry["id"]
                        if device_id in self._devices and device_id not in targets:
                            raise ValueError(
                                "Device configuration changed; reload Bean"
                            )
                        device = self._make_device(entry, register=False)
                        if device is not None:
                            replacements[device_id] = device
                    save_device_configs(updated, self._config_path)
                except BaseException:
                    for name, value in previous_keys.items():
                        if value is None:
                            os.environ.pop(name, None)
                        else:
                            os.environ[name] = value
                    raise
                self._configs = updated
                for device_id, device in replacements.items():
                    old_resolver = self._resolvers.pop(device_id, None)
                    if old_resolver is not None:
                        old_resolver.close()
                    self._resolvers[device_id] = device._resolver
                    self._devices[device_id] = device
                    self._locks.setdefault(device_id, asyncio.Lock())
                    self._publish(device, self._unknown(device, "Checking connection…"))
        # A slow/unreachable device must not hold up saving the other matches.
        # Normal polling and the UI's CHECK action observe the new adapters.

    async def update_device(self, device_id: str, changes: dict) -> DeviceState:
        lock = self._locks[device_id]
        async with lock:
            async with self._config_lock:
                if self._locks.get(device_id) is not lock:
                    raise KeyError(device_id)
                entry = self.get_config(device_id)
                if entry["type"] == "mock" and changes.keys() - {
                    "name",
                    "room",
                    "category",
                    "subtype",
                }:
                    raise ValueError(
                        "Only name, room and classification can be edited for an existing mock device"
                    )
                entry.update(changes)
                Classification.model_validate(entry)
                self._check_unique_connection(entry, exclude_id=device_id)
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
                save_device_configs(updated, self._config_path)
                old_resolver = self._resolvers.pop(device_id, None)
                if old_resolver is not None:
                    old_resolver.close()
                if isinstance(device, TuyaDevice) and device._resolver is not None:
                    self._resolvers[device_id] = device._resolver
                self._devices[device_id] = device
                self._configs = updated
                self._state_cache.pop(device_id, None)
            state = await device.get_state()
            return self._publish(device, state)

    async def command(self, device_id: str, action: str) -> DeviceState:
        record = await self.submit_command([device_id], action).wait()
        result = record.results[0]
        if result.state is None:
            raise KeyError(device_id)
        return result.state

    def submit_command(
        self,
        device_ids: list[str],
        action: str,
        *,
        room_toggle: bool = False,
        registry_token=None,
        coalesce_pending: bool = False,
    ) -> CommandHandle:
        if action not in {"on", "off", "toggle"}:
            raise ValueError("Unknown power action")
        # Capture object identity and locks at acceptance, not after waiting.
        targets = {
            id: (self._devices[id], self._locks[id]) for id in sorted(set(device_ids))
        }

        async def execute(record: CommandRecord) -> None:
            async with AsyncExitStack() as stack:
                for _, lock in targets.values():
                    await stack.enter_async_context(lock)
                if (
                    registry_token is not None
                    and self.registry_token() != registry_token
                ):
                    for outcome in record.results:
                        outcome.status, outcome.error = "failed", "registry_changed"
                    return
                valid: list[DeviceOutcome] = []
                for outcome in record.results:
                    device, _ = targets[outcome.device_id]
                    if self._devices.get(device.id) is not device:
                        outcome.status, outcome.error = "failed", "device_changed"
                    else:
                        valid.append(outcome)
                selected_action = action
                if room_toggle and action == "toggle":
                    # Cache reads are a coherent logical snapshot while all
                    # members are owned. Refresh missing entries before deciding.
                    async def initial(outcome):
                        device, _ = targets[outcome.device_id]
                        if device.id not in self._state_cache:
                            try:
                                self._publish(device, await device.get_state())
                            except Exception:
                                if self._devices.get(device.id) is device:
                                    self._publish(
                                        device,
                                        self._unknown(device, "State unavailable"),
                                    )
                                else:
                                    outcome.status, outcome.error = (
                                        "failed",
                                        "device_changed",
                                    )

                    await asyncio.gather(*(initial(outcome) for outcome in valid))
                    valid = [r for r in valid if r.status != "failed"]
                    online = [
                        self._state_cache[r.device_id]
                        for r in valid
                        if self._state_cache[r.device_id].online
                    ]
                    selected_action = (
                        "off" if online and all(s.on for s in online) else "on"
                    )
                results = await asyncio.gather(
                    *(
                        self._apply(
                            targets[outcome.device_id][0], selected_action, outcome
                        )
                        for outcome in valid
                    ),
                    return_exceptions=True,
                )
                for outcome, result in zip(valid, results):
                    if isinstance(result, asyncio.CancelledError):
                        outcome.status, outcome.error = "cancelled", "cancelled"
                        outcome.uncertain = outcome.attempted

        return self.scheduler.submit(
            targets, action, execute, coalesce_pending=coalesce_pending
        )

    async def _apply(
        self, device: SmartDevice, action: str, outcome: DeviceOutcome
    ) -> None:
        outcome.status = "running"
        try:
            if "switch" not in device.capabilities:
                outcome.status, outcome.error = "failed", "unsupported_capability"
                outcome.state = self.get_state(device.id)
                return
            target = action == "on"
            if action == "toggle":
                current = await device.get_state()
                if not current.online or current.on is None:
                    outcome.state = self._publish(device, current)
                    outcome.status, outcome.error = "failed", "device_unavailable"
                    return
                target = not current.on
            if self._devices.get(device.id) is not device:
                outcome.status, outcome.error = "failed", "device_changed"
                return
            outcome.attempted = True
            result = await (device.turn_on() if target else device.turn_off())
            if result.online:
                result = await device.get_state()
            outcome.state = self._publish(device, result)
            if result.online and result.on is target:
                outcome.status = "completed"
            else:
                outcome.status, outcome.error = "failed", "unconfirmed"
                outcome.uncertain = True
        except asyncio.CancelledError:
            if outcome.attempted and self._devices.get(device.id) is device:
                outcome.state = self._publish(
                    device, self._unknown(device, "Command outcome uncertain")
                )
            raise
        except Exception:
            outcome.status = "failed"
            outcome.error = (
                "communication_error"
                if self._devices.get(device.id) is device
                else "device_changed"
            )
            outcome.uncertain = outcome.attempted
            if self._devices.get(device.id) is device:
                outcome.state = self._publish(
                    device, self._unknown(device, "Device communication failed")
                )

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
            self._check_unique_connection(entry)
            entry["id"] = self._unique_id(entry["id"])
            device = self._make_device(entry, register=False)
            if device is None:
                raise ValueError(
                    f"could not create a device of type {entry.get('type')!r}"
                )
            updated = [*self._configs, entry]
            save_device_configs(updated, self._config_path)
            if isinstance(device, TuyaDevice) and device._resolver is not None:
                self._resolvers[device.id] = device._resolver
            self._devices[device.id] = device
            self._locks[device.id] = asyncio.Lock()
            self._configs = updated
            lock = self._locks[device.id]
            await lock.acquire()  # New lock: immediate, before exposing an await.
        # Recovery may persist an address; never poll while holding config lock.
        try:
            return self._publish(device, await device.get_state())
        finally:
            lock.release()

    async def remove_device(self, device_id: str) -> None:
        if device_id not in self._devices:
            raise KeyError(device_id)

        async with self._config_lock:
            if device_id not in self._devices:
                raise KeyError(device_id)
            updated = [e for e in self._configs if e.get("id") != device_id]
            save_device_configs(updated, self._config_path)
            resolver = self._resolvers.pop(device_id, None)
            if resolver is not None:
                resolver.close()
            del self._devices[device_id]
            del self._locks[device_id]
            self._state_cache.pop(device_id, None)
            self._configs = updated
            self.revision += 1

    def room_device_ids(self, room: str) -> list[str]:
        return [d.id for d in self._devices.values() if d.room == room]

    async def command_room(self, room: str, action: str) -> list[DeviceState]:
        device_ids = self.room_device_ids(room)
        if not device_ids:
            raise KeyError(room)

        record = await self.submit_command(device_ids, action, room_toggle=True).wait()
        return [
            outcome.state for outcome in record.results if outcome.state is not None
        ]
