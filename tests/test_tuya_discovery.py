import io
import json
import shutil
import socket
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.devices import tuya_broadcast
from scripts import discover_tuya


def network_address(
    address, netmask, *, broadcast=None, ptp=None, family=socket.AF_INET
):
    return SimpleNamespace(
        family=family,
        address=address,
        netmask=netmask,
        broadcast=broadcast,
        ptp=ptp,
    )


def test_active_broadcast_targets_use_each_up_lan_subnet(monkeypatch):
    psutil = SimpleNamespace(
        net_if_addrs=lambda: {
            "en0": [network_address("192.168.0.61", "255.255.255.0")],
            "ethernet": [network_address("10.20.0.4", "255.255.0.0")],
            "utun3": [network_address("10.8.0.2", "255.255.255.255", ptp="10.8.0.1")],
            "lo0": [network_address("127.0.0.1", "255.0.0.0")],
            "down0": [network_address("172.16.0.4", "255.255.255.0")],
        },
        net_if_stats=lambda: {
            name: SimpleNamespace(isup=name != "down0")
            for name in ["en0", "ethernet", "utun3", "lo0", "down0"]
        },
    )
    monkeypatch.setitem(sys.modules, "psutil", psutil)

    assert discover_tuya.active_broadcast_targets() == (
        discover_tuya.BroadcastTarget("en0", "192.168.0.61", "192.168.0.255"),
        discover_tuya.BroadcastTarget("ethernet", "10.20.0.4", "10.20.255.255"),
    )


def test_scan_lan_overrides_tinytuya_only_during_discovery(monkeypatch, capsys):
    scanner = pytest.importorskip("tinytuya.scanner")
    original = scanner.get_ip_to_broadcast
    target = discover_tuya.BroadcastTarget("en0", "192.168.0.61", "192.168.0.255")
    monkeypatch.setattr(tuya_broadcast, "active_broadcast_targets", lambda: (target,))
    scan = Mock(side_effect=lambda seconds: (seconds, scanner.get_ip_to_broadcast()))

    assert discover_tuya.scan_lan(scan, 18) == (
        18,
        {"192.168.0.255": "192.168.0.61"},
    )
    assert scanner.get_ip_to_broadcast is original
    assert "interface en0: source 192.168.0.61, broadcast 192.168.0.255" in (
        capsys.readouterr().err
    )


@pytest.fixture
def encryption(tmp_path, monkeypatch):
    if not shutil.which("sops") or not shutil.which("age-keygen"):
        pytest.skip("SOPS and age-keygen are needed for the encryption round-trip")
    key_file = tmp_path / "test-age-key.txt"
    subprocess.run(["age-keygen", "-o", str(key_file)], check=True, capture_output=True)
    recipient = subprocess.run(
        ["age-keygen", "-y", str(key_file)], check=True, capture_output=True, text=True
    ).stdout.strip()
    monkeypatch.setenv("SOPS_AGE_KEY_FILE", str(key_file))
    monkeypatch.delenv("SOPS_AGE_KEY", raising=False)
    monkeypatch.setattr(discover_tuya, "KEYS_FILE", tmp_path / "secrets" / "tuya.env")
    monkeypatch.setattr(
        discover_tuya, "CATALOG_PATH", tmp_path / "config" / "discovered.json"
    )
    monkeypatch.setattr(
        discover_tuya, "DEVICES_CONFIG_PATH", tmp_path / "config" / "devices.json"
    )
    return recipient


def decrypt_keys():
    return json.loads(
        discover_tuya.sops(
            [
                "decrypt",
                "--output-type",
                "json",
                str(discover_tuya.KEYS_FILE),
            ]
        )
    )


def test_sops_encrypts_keys_and_exec_env_injects_them(encryption):
    keys = {"BEAN_TUYA_KEY_TEST": "fake$#=test_key12"}
    discover_tuya.save_keys(discover_tuya.encrypt(keys, encryption))
    content = discover_tuya.KEYS_FILE.read_text()
    assert keys["BEAN_TUYA_KEY_TEST"] not in content
    assert "ENC[" in content
    assert decrypt_keys() == keys
    result = discover_tuya.sops(
        [
            "exec-env",
            str(discover_tuya.KEYS_FILE),
            f"""{sys.executable} -c 'import os; assert os.environ["BEAN_TUYA_KEY_TEST"] == "fake$#=test_key12"' """,
        ]
    )
    assert result == ""


def test_discovery_merges_keys_without_persisting_session(
    encryption, monkeypatch, capsys
):
    cloud = pytest.importorskip("tuya_local_bridge.cloud")
    discovery = pytest.importorskip("tuya_local_bridge.discovery")
    models = pytest.importorskip("tuya_local_bridge.models")
    old_keys = {"BEAN_TUYA_KEY_PREVIOUS": "previous-key"}
    discover_tuya.save_keys(discover_tuya.encrypt(old_keys, encryption))
    session = Mock()
    session.devices.return_value = [
        models.CloudDevice(
            id="test123", name="Lamp", local_key="new-secret-key", wan_ip="203.0.113.5"
        ),
        models.CloudDevice(id="offline123", name="Offline", local_key="offline-secret"),
    ]
    constructor = Mock(return_value=session)
    monkeypatch.setattr(cloud, "TuyaCloudSession", constructor)
    monkeypatch.setattr(
        cloud, "login_interactive", Mock(return_value={"access_token": "fake-token"})
    )
    scan = Mock(
        return_value=[models.LanDevice(id="test123", ip="192.168.1.50", version="3.5")]
    )
    monkeypatch.setattr(discovery, "scan", scan)
    monkeypatch.setattr("builtins.input", lambda prompt: "fake-user-code")
    monkeypatch.setattr(sys, "argv", ["discover_tuya", "--age", encryption])
    discover_tuya.main()
    constructor.assert_called_once_with({"access_token": "fake-token"})
    scan.assert_called_once_with(18)
    output = capsys.readouterr()
    entries = json.loads(output.out)
    assert entries[0]["address"] == "192.168.1.50"
    assert "cloud-only: 1" in output.err
    assert all(
        secret not in output.out + output.err
        for secret in ["new-secret-key", "offline-secret", "fake-token"]
    )
    assert decrypt_keys() == {**old_keys, entries[0]["local_key_env"]: "new-secret-key"}
    assert list(discover_tuya.KEYS_FILE.parent.iterdir()) == [discover_tuya.KEYS_FILE]
    catalog = json.loads(discover_tuya.CATALOG_PATH.read_text())
    assert catalog["devices"][0]["dev_id"] == "test123"
    assert "new-secret-key" not in discover_tuya.CATALOG_PATH.read_text()
    configs = json.loads(discover_tuya.DEVICES_CONFIG_PATH.read_text())
    assert any(entry.get("dev_id") == "test123" for entry in configs)
    assert "new-secret-key" not in discover_tuya.DEVICES_CONFIG_PATH.read_text()

    # Rerunning discovery refreshes connection details without discarding edits.
    saved = next(entry for entry in configs if entry.get("dev_id") == "test123")
    saved.update(name="Reading lamp", room="Study", switch_dps=20)
    discover_tuya.DEVICES_CONFIG_PATH.write_text(json.dumps(configs))
    scan.return_value = [
        models.LanDevice(id="test123", ip="192.168.1.51", version="3.5")
    ]
    discover_tuya.main()
    again = json.loads(discover_tuya.DEVICES_CONFIG_PATH.read_text())
    assert len(again) == len(configs)
    assert next(entry for entry in again if entry.get("dev_id") == "test123") == {
        **saved,
        "address": "192.168.1.51",
    }


def test_subsequent_encryption_reuses_saved_age_recipient(encryption):
    discover_tuya.save_keys(
        discover_tuya.encrypt({"BEAN_TUYA_KEY_TEST": "old-key"}, encryption)
    )
    discover_tuya.save_keys(
        discover_tuya.encrypt({"BEAN_TUYA_KEY_TEST": "new-key"}, None)
    )
    assert decrypt_keys() == {"BEAN_TUYA_KEY_TEST": "new-key"}


async def test_backend_loads_keys_through_with_secrets_without_plaintext_files(
    encryption,
):
    from app.devices.setup_service import load_encrypted_keys

    if not shutil.which("with-secrets"):
        pytest.skip("with-secrets is needed for the consumer round-trip")
    keys = {"BEAN_TUYA_KEY_TEST": "fake$#=test_key12"}
    discover_tuya.save_keys(discover_tuya.encrypt(keys, encryption))
    assert await load_encrypted_keys(discover_tuya.KEYS_FILE, set(keys)) == keys
    assert list(discover_tuya.KEYS_FILE.parent.iterdir()) == [discover_tuya.KEYS_FILE]


def test_ui_worker_emits_qr_and_saves_catalog_without_writing_live_config(
    encryption, monkeypatch, capsys
):
    cloud = pytest.importorskip("tuya_local_bridge.cloud")
    discovery = pytest.importorskip("tuya_local_bridge.discovery")
    models = pytest.importorskip("tuya_local_bridge.models")
    session = Mock()
    session.devices.return_value = [
        models.CloudDevice(id="test123", name="Lamp", local_key="new-secret-key")
    ]
    monkeypatch.setattr(cloud, "TuyaCloudSession", Mock(return_value=session))

    def login(user_code, show_qr):
        assert user_code == "test-user-code"
        show_qr(SimpleNamespace(payload="test-qr-payload"))
        return {"access_token": "fake-token"}

    monkeypatch.setattr(cloud, "login_interactive", login)
    monkeypatch.setattr(
        discovery,
        "scan",
        lambda seconds: [
            models.LanDevice(id="test123", ip="192.168.1.50", version="3.5")
        ],
    )
    monkeypatch.setattr(sys, "argv", ["discover_tuya", "--ui"])
    monkeypatch.setattr(
        sys,
        "stdin",
        io.StringIO(
            json.dumps(
                {
                    "user_code": "test-user-code",
                    "age": encryption,
                }
            )
        ),
    )
    discover_tuya.main()
    output = capsys.readouterr()
    events = [json.loads(line) for line in output.out.splitlines()]
    assert [event["status"] for event in events] == ["waiting", "scanning", "complete"]
    assert events[0]["qr"].startswith("data:image/svg+xml;base64,")
    assert "new-secret-key" not in output.out + output.err
    assert discover_tuya.CATALOG_PATH.exists()
    assert not discover_tuya.DEVICES_CONFIG_PATH.exists()


def test_failed_encryption_does_not_overwrite_existing_keys(encryption):
    discover_tuya.save_keys(
        discover_tuya.encrypt({"BEAN_TUYA_KEY_TEST": "old-key"}, encryption)
    )
    original = discover_tuya.KEYS_FILE.read_bytes()
    with pytest.raises(RuntimeError, match="SOPS failed"):
        discover_tuya.save_keys(
            discover_tuya.encrypt(
                {"BEAN_TUYA_KEY_TEST": "new-key"}, "invalid-recipient"
            )
        )
    assert discover_tuya.KEYS_FILE.read_bytes() == original
