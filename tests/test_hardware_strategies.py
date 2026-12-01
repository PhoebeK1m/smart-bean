import argparse
import json

import pytest

from evaluation.compare_hardware_strategies import ObservedDevice, run, trial
from evaluation.experiment_device import ExperimentDevice


@pytest.mark.parametrize("count", [2, 3, 4, 5])
@pytest.mark.parametrize(
    "strategy,window", [("baseline", 0), ("coalesce", 0), ("coalesce", 100)]
)
async def test_matched_trials(count, strategy, window):
    device = ObservedDevice(
        ExperimentDevice("light", "Test", True, read_ms=0, write_ms=0, confirm_ms=0)
    )
    result = await trial(device, strategy, window, count, True, 0)
    expected = count if strategy == "baseline" else count % 2
    assert result["correct"]
    assert result["write_attempts"] == expected
    assert result["confirmed_state_transitions"] == expected
    assert all(
        r["accepted_at"] <= r["started_at"] <= r["finished_at"]
        for r in result["commands"]
    )
    if strategy == "coalesce":
        assert result["batches"][0]["commands"] == list(range(1, count + 1))


async def test_restores_after_trial_failure(tmp_path, monkeypatch):
    from evaluation import compare_hardware_strategies as module

    device = ExperimentDevice(
        "light", "Test", True, read_ms=0, write_ms=0, confirm_ms=0
    )
    monkeypatch.setattr(
        module, "load_device_configs", lambda: [{"id": "light", "type": "tuya"}]
    )
    monkeypatch.setattr(module, "_build_device", lambda entry: device)

    async def fail(*args):
        await device.turn_off()
        raise RuntimeError("injected failure")

    monkeypatch.setattr(module, "trial", fail)
    output = tmp_path / "results.json"
    args = argparse.Namespace(
        hardware=True, device="light", repetitions=2, cooldown=0, seed=0, output=output
    )
    with pytest.raises(RuntimeError, match="injected failure"):
        await run(args)
    assert device.physical is True
    assert json.loads(output.read_text())["restored"] is True
