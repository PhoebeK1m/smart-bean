import asyncio
import errno
import json
from unittest.mock import AsyncMock, Mock

import pytest

from app.devices import manager as manager_module
from app.devices import tuya_discovery, tuya_resolver
from app.devices.manager import DeviceManager
from app.devices.tuya_discovery import RecoveryError, TuyaLanDiscovery

OLD = "192.168.0.187"
NEW = "192.168.0.204"
ENTRY = {
    "id": "plug",
    "name": "Plug",
    "type": "tuya",
    "dev_id": "paired-id",
    "address": OLD,
    "local_key_env": "BEAN_TUYA_KEY_TEST",
    "version": 3.5,
    "switch_dps": 20,
    "room": "Office",
    "custom": "preserve-me",
}
NETWORK_ERROR = {"Error": "sensitive-payload", "Err": "901"}


@pytest.fixture
def setup(tmp_path, monkeypatch):
    path = tmp_path / "devices.json"
    path.write_text(json.dumps([ENTRY]))
    monkeypatch.setattr(manager_module, "DEVICES_CONFIG_PATH", path)
    monkeypatch.setenv("BEAN_TUYA_KEY_TEST", "fake-secret")
    world = {"reachable": {NEW}, "on": False, "commands": [], "clients": []}

    class Client:
        def __init__(self, dev_id, address, key, version):
            assert dev_id == "paired-id"
            assert key == "fake-secret"
            assert version == 3.5
            self.address = address
            world["clients"].append(self)

        set_socketTimeout = Mock()
        set_socketRetryLimit = Mock()
        set_socketRetryDelay = Mock()
        close = Mock()

        def status(self):
            if self.address not in world["reachable"]:
                return world.get("error", NETWORK_ERROR)
            return {"dps": {"20": world["on"]}}

        def set_status(self, on, switch):
            assert switch == 20
            world["commands"].append((self.address, on))
            if world.get("lost_ack"):
                world["lost_ack"] = False
                world["on"] = on
                return NETWORK_ERROR
            if self.address not in world["reachable"]:
                return NETWORK_ERROR
            world["on"] = on
            return {}

    monkeypatch.setattr(tuya_resolver.tinytuya, "OutletDevice", Client)
    manager = DeviceManager([dict(ENTRY)])
    manager._discovery.discover = AsyncMock(
        return_value=[{"dev_id": "paired-id", "address": NEW}]
    )
    return manager, world, path


async def test_recovery_persists_then_restart_uses_verified_address(setup):
    manager, world, path = setup
    await manager.refresh_all()
    assert manager.get_state("plug").online
    saved = json.loads(path.read_text())
    assert saved == [dict(ENTRY, address=NEW)]
    assert "fake-secret" not in path.read_text()
    assert manager._resolvers["plug"].last_verified is not None
    restart = DeviceManager(saved)
    restart._discovery.discover = AsyncMock()
    await restart.refresh_all()
    assert restart.get_state("plug").online
    restart._discovery.discover.assert_not_called()


async def test_working_address_never_scans_or_writes(setup):
    manager, world, path = setup
    world["reachable"].add(OLD)
    before = path.read_bytes()
    await manager.refresh_all()
    assert manager.get_state("plug").online
    manager._discovery.discover.assert_not_called()
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    "results,reachable,reason",
    [
        ([], {NEW}, "not_found"),
        ([{"dev_id": "wrong-id", "address": NEW}], {NEW}, "not_found"),
        ([{"dev_id": "paired-id", "address": NEW}], set(), "verification_failed"),
        (
            [
                {"dev_id": "paired-id", "address": NEW},
                {"dev_id": "paired-id", "address": "192.168.0.205"},
            ],
            {NEW, "192.168.0.205"},
            "ambiguous_identity",
        ),
    ],
)
async def test_untrusted_or_ambiguous_results_preserve_config(
    setup, results, reachable, reason
):
    manager, world, path = setup
    world["reachable"] = reachable
    manager._discovery.discover.return_value = results
    before = path.read_bytes()
    await manager.refresh_all()
    state = manager.get_state("plug")
    assert not state.online
    assert reason in state.error
    assert "Local Network" in state.error
    assert path.read_bytes() == before


async def test_only_authenticated_candidate_is_accepted(setup):
    manager, _, path = setup
    manager._discovery.discover.return_value.append(
        {"dev_id": "paired-id", "address": "192.168.0.205"}
    )
    await manager.refresh_all()
    assert json.loads(path.read_text())[0]["address"] == NEW


async def test_unchanged_verified_address_does_not_write(setup, monkeypatch):
    manager, world, _ = setup
    world["reachable"].add(OLD)
    manager._discovery.discover.return_value = [{"dev_id": "paired-id", "address": OLD}]
    save = Mock()
    monkeypatch.setattr(manager_module, "save_device_configs", save)
    assert await manager._resolvers["plug"].rediscover() == OLD
    save.assert_not_called()


@pytest.mark.parametrize("code", ["914", "904", "903", "907", "unknown"])
async def test_non_network_errors_never_scan(setup, code, caplog):
    manager, world, _ = setup
    world["error"] = {"Error": "fake-secret", "Err": code}
    await manager.refresh_all()
    manager._discovery.discover.assert_not_called()
    assert not manager.get_state("plug").online
    assert "fake-secret" not in caplog.text


async def test_permission_denial_is_actionable_without_scan(setup):
    manager, _, _ = setup
    manager._devices["plug"]._device.status = Mock(
        side_effect=PermissionError(errno.EACCES, "secret")
    )
    await manager.refresh_all()
    manager._discovery.discover.assert_not_called()
    assert "Local Network" in manager.get_state("plug").error


async def test_failed_recovery_cooldown_and_concurrent_requests(setup):
    manager, _, _ = setup
    manager._discovery.discover.return_value = []
    resolver = manager._resolvers["plug"]
    results = await asyncio.gather(
        *(resolver.rediscover() for _ in range(4)), return_exceptions=True
    )
    assert all(isinstance(result, RecoveryError) for result in results)
    manager._discovery.discover.assert_awaited_once()
    resolver._retry_after = 0
    with pytest.raises(RecoveryError):
        await resolver.rediscover()
    assert manager._discovery.discover.await_count == 2


async def test_successful_concurrent_requests_share_verification(setup):
    manager, _, _ = setup
    resolver = manager._resolvers["plug"]
    results = await asyncio.gather(*(resolver.rediscover() for _ in range(4)))
    assert results == [NEW] * 4
    manager._discovery.discover.assert_awaited_once()


async def test_lost_command_ack_reconciles_without_replaying(setup):
    manager, world, _ = setup
    world["lost_ack"] = True
    state = await manager.command("plug", "on")
    assert state.on is True
    assert world["commands"] == [(OLD, True)]


async def test_explicit_state_retried_once_after_recovery(setup):
    manager, world, _ = setup
    state = await manager.command("plug", "on")
    assert state.on is True
    assert world["commands"] == [(OLD, True), (NEW, True)]


async def test_recovery_does_not_replay_unknown_operations(setup):
    manager, world, _ = setup
    device = manager._devices["plug"]
    device._device.custom_action = Mock(return_value=NETWORK_ERROR)
    assert await device._call("custom_action") is None
    device._device.custom_action.assert_called_once()
    assert world["commands"] == []


async def test_remove_during_recovery_does_not_resurrect_device(setup):
    manager, _, path = setup
    entered, release = asyncio.Event(), asyncio.Event()

    async def discovery():
        entered.set()
        await release.wait()
        return [{"dev_id": "paired-id", "address": NEW}]

    manager._discovery.discover = discovery
    pending = asyncio.create_task(manager.refresh_all())
    await entered.wait()
    await manager.remove_device("plug")
    release.set()
    await pending
    assert manager.list_states() == []
    assert json.loads(path.read_text()) == []


async def test_add_can_recover_without_config_lock_deadlock(setup):
    _, _, path = setup
    manager = DeviceManager([])
    manager._discovery.discover = AsyncMock(
        return_value=[{"dev_id": "paired-id", "address": NEW}]
    )
    state = await asyncio.wait_for(manager.add_device(dict(ENTRY)), 2)
    assert state.online
    assert json.loads(path.read_text())[0]["address"] == NEW


async def test_manual_address_edit_is_not_overwritten(setup):
    manager, _, path = setup
    path.write_text(json.dumps([dict(ENTRY, address="192.168.0.250")]))
    await manager.refresh_all()
    assert "configuration_changed" in manager.get_state("plug").error
    assert json.loads(path.read_text())[0]["address"] == "192.168.0.250"


async def test_persistence_failure_does_not_accept_candidate(setup, monkeypatch):
    manager, _, path = setup
    monkeypatch.setattr(
        manager_module, "save_device_configs", Mock(side_effect=OSError("secret"))
    )
    await manager.refresh_all()
    assert "persistence_failed" in manager.get_state("plug").error
    assert manager._resolvers["plug"].address == OLD
    assert json.loads(path.read_text())[0]["address"] == OLD


async def test_shared_scan_and_expiring_cooldown(monkeypatch):
    discovery = TuyaLanDiscovery()
    scan = AsyncMock(return_value=[])
    monkeypatch.setattr(discovery, "_scan", scan)
    await asyncio.gather(*(discovery.discover() for _ in range(5)))
    await discovery.discover()
    scan.assert_awaited_once()
    discovery._expires = 0
    await discovery.discover()
    assert scan.await_count == 2
    await discovery.close()


async def test_worker_timeout_kills_process(monkeypatch):
    process = Mock(returncode=None)
    process.communicate = AsyncMock(side_effect=TimeoutError)
    process.wait = AsyncMock()
    monkeypatch.setattr(
        tuya_discovery.asyncio,
        "create_subprocess_exec",
        AsyncMock(return_value=process),
    )
    discovery = TuyaLanDiscovery()
    with pytest.raises(RecoveryError, match="discovery_timeout"):
        await discovery.discover()
    process.kill.assert_called_once()
    process.wait.assert_awaited()
    await discovery.close()


async def test_cancellation_stops_worker(monkeypatch):
    started = asyncio.Event()
    process = Mock(returncode=None)

    async def communicate():
        started.set()
        await asyncio.Event().wait()

    process.communicate = communicate
    process.wait = AsyncMock()
    monkeypatch.setattr(
        tuya_discovery.asyncio,
        "create_subprocess_exec",
        AsyncMock(return_value=process),
    )
    discovery = TuyaLanDiscovery()
    pending = asyncio.create_task(discovery.discover())
    await started.wait()
    pending.cancel()
    with pytest.raises(asyncio.CancelledError):
        await pending
    process.kill.assert_called_once()
    await discovery.close()


def test_scanner_uses_no_keys_or_files_and_preserves_duplicate_ids(monkeypatch):
    from tinytuya import scanner

    scan = Mock(
        return_value={
            "one": {"gwId": "paired-id", "ip": NEW, "key": "secret"},
            "two": {"gwId": "paired-id", "ip": OLD},
            "invalid": {"gwId": "paired-id", "ip": "garbage"},
            "loopback": {"gwId": "paired-id", "ip": "127.0.0.1"},
            "missing-id": {"ip": NEW},
        }
    )
    monkeypatch.setattr(scanner, "devices", scan)
    result = tuya_discovery.scan_once(10)
    assert result == [
        {"dev_id": "paired-id", "address": OLD},
        {"dev_id": "paired-id", "address": NEW},
    ]
    assert scan.call_args.kwargs["tuyadevices"] == [{"id": "", "key": "", "name": ""}]
    assert scan.call_args.kwargs["byID"] is False
    assert scan.call_args.kwargs["poll"] is False
    assert "secret" not in json.dumps(result)
