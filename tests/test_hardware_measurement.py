"""The measurement harness must restore hardware even when observation fails."""

from argparse import Namespace

import httpx
import pytest

from evaluation import measure_hardware


@pytest.mark.parametrize("bad_observation", [False, True])
async def test_hardware_harness_restores_with_old_schema(
    tmp_path, monkeypatch, bad_observation
):
    physical = True
    commands = {}
    fault_remaining = bad_observation

    def response(request):
        nonlocal physical, fault_remaining
        if request.url.path.endswith("/check"):
            return httpx.Response(
                200, json={"type": "tuya", "online": True, "on": physical}
            )
        if request.method == "POST":
            import json

            action = json.loads(request.content)["action"]
            physical = not physical if action == "toggle" else action == "on"
            id = str(len(commands) + 1)
            commands[id] = {
                "id": id,
                "sequence": int(id),
                "action": action,
                "status": "completed",
                "results": [{"state": {"on": physical}}],
            }
            return httpx.Response(202, json={**commands[id], "status": "queued"})
        if fault_remaining:
            fault_remaining = False
            return httpx.Response(503)
        return httpx.Response(200, json=commands[request.url.path.rsplit("/", 1)[-1]])

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(response), base_url="http://127.0.0.1"
    )
    monkeypatch.setattr(measure_hardware.httpx, "AsyncClient", lambda **kwargs: client)
    args = Namespace(
        url="http://127.0.0.1",
        device="light",
        allow_switch=True,
        reads=1,
        output=tmp_path / "measurement.json",
    )
    if bad_observation:
        with pytest.raises(httpx.HTTPStatusError):
            await measure_hardware.measure(args)
    else:
        await measure_hardware.measure(args)
    assert physical is True
    import json

    assert json.loads(args.output.read_text())["restored"] is True
