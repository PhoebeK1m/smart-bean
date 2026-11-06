import json
from unittest.mock import Mock

import pytest

from scripts import test_plug


@pytest.fixture
def plug(tmp_path, monkeypatch):
    config = tmp_path / "devices.json"
    config.write_text(
        json.dumps(
            [
                {
                    "id": "plug",
                    "type": "tuya",
                    "dev_id": "test-device",
                    "address": "192.0.2.1",
                    "local_key_env": "BEAN_TUYA_KEY_TEST",
                    "version": 3.5,
                    "switch_dps": 20,
                }
            ]
        )
    )
    monkeypatch.setattr(test_plug, "CONFIG", config)
    monkeypatch.setenv("BEAN_TUYA_KEY_TEST", "fake-secret")
    device = Mock()
    device.set_status.return_value = {}
    monkeypatch.setattr(test_plug.tinytuya, "OutletDevice", Mock(return_value=device))
    monkeypatch.setattr(test_plug.time, "sleep", Mock())
    return device


def test_cycle_reads_back_both_states(plug):
    plug.status.side_effect = [
        {"dps": {"20": True}},
        {"dps": {"20": False}},
        {"dps": {"20": True}},
    ]
    assert test_plug.main([]) == 0
    assert [call.args for call in plug.set_status.call_args_list] == [
        (False, 20),
        (True, 20),
    ]
    plug.close.assert_called_once()


def test_status_only_never_switches(plug):
    plug.status.return_value = {"dps": {"20": False}}
    assert test_plug.main(["--status-only"]) == 0
    plug.set_status.assert_not_called()


def test_connection_error_is_sanitized_and_never_switches(plug, capsys):
    plug.status.return_value = {
        "Error": "fake-secret",
        "Err": "901",
        "Payload": "fake-secret",
    }
    assert test_plug.main([]) == 1
    plug.set_status.assert_not_called()
    output = capsys.readouterr()
    assert "901" in output.err
    assert "fake-secret" not in output.out + output.err


def test_failed_off_readback_still_attempts_on(plug):
    plug.status.side_effect = [
        {"dps": {"20": True}},
        {"dps": {"20": True}},
        {"dps": {"20": True}},
    ]
    assert test_plug.main([]) == 1
    assert [call.args for call in plug.set_status.call_args_list] == [
        (False, 20),
        (True, 20),
    ]
