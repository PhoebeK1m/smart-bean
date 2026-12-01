"""Measure an existing Bean backend; switching requires --allow-switch.

Uses the backend's normal device adapter and scheduler. These are baseline API
measurements, not direct wire timings or measurements of experimental strategies.
"""

import argparse
import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic
from urllib.parse import quote, urlparse

import httpx


async def measure(args):
    if urlparse(args.url).hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("Use the local Bean backend")
    report = {
        "kind": "actual hardware through baseline Bean API",
        "date": datetime.now(UTC).isoformat(),
        "device": args.device,
        "read_ms": [],
        "commands": [],
        "restored": None,
    }
    pending = {}
    async with httpx.AsyncClient(base_url=args.url, timeout=40) as client:

        async def read():
            began = monotonic()
            response = await client.post(
                f"/api/devices/{quote(args.device, safe='')}/check"
            )
            response.raise_for_status()
            state = response.json()
            if state.get("type") == "mock":
                raise RuntimeError("Refusing to label a mock device as real hardware")
            if not state["online"] or not isinstance(state["on"], bool):
                raise RuntimeError(
                    "Selected device did not report a known physical state"
                )
            return state["on"], (monotonic() - began) * 1000

        async def submit(action):
            began = monotonic()
            response = await client.post(
                "/api/commands", json={"device_ids": [args.device], "action": action}
            )
            response.raise_for_status()
            receipt = response.json()
            receipt["client_started_at"] = began
            item = receipt, (monotonic() - began) * 1000
            pending[receipt["id"]] = item
            return item

        async def finish(receipt, acceptance_ms):
            deadline = monotonic() + 90
            while monotonic() < deadline:
                response = await client.get(f"/api/commands/{receipt['id']}")
                response.raise_for_status()
                record = response.json()
                if record["status"] in {"completed", "failed", "cancelled"}:
                    timed = record.get("finished_at") is not None
                    result = {
                        "sequence": record["sequence"],
                        "action": record["action"],
                        "status": record["status"],
                        "acceptance_roundtrip_ms": acceptance_ms,
                        "receipt_status": receipt["status"],
                        "accepted_at": record.get("accepted_at"),
                        "started_at": record.get("started_at"),
                        "finished_at": record.get("finished_at"),
                        "completion_ms": (record["finished_at"] - record["accepted_at"])
                        * 1000
                        if timed
                        else None,
                        "execution_ms": (record["finished_at"] - record["started_at"])
                        * 1000
                        if timed
                        else None,
                        "client_completion_ms": (
                            monotonic() - receipt["client_started_at"]
                        )
                        * 1000,
                        "reported_on": record["results"][0]["state"]["on"]
                        if record["results"][0]["state"]
                        else None,
                    }
                    pending.pop(receipt["id"], None)
                    return result
                await asyncio.sleep(0.025)
            raise TimeoutError("Accepted command has not settled; inspect backend")

        initial, first_read = await read()
        report.update(initial=initial, read_ms=[first_read])
        try:
            for _ in range(args.reads - 1):
                _, elapsed = await read()
                report["read_ms"].append(elapsed)
            if args.allow_switch:
                # Explicit inverse and restore; then two genuinely overlapping
                # toggle requests. Only four normal device writes in this trial.
                for action in ("off" if initial else "on", "on" if initial else "off"):
                    result = await finish(*(await submit(action)))
                    report["commands"].append(result)
                    if result["status"] != "completed":
                        raise RuntimeError("Hardware command failed")
                submissions = await asyncio.gather(
                    submit("toggle"), submit("toggle"), return_exceptions=True
                )
                for item in submissions:
                    if isinstance(item, BaseException):
                        raise item
                results = await asyncio.gather(*(finish(*item) for item in submissions))
                report["commands"].extend(results)
                if any(item["status"] != "completed" for item in results):
                    raise RuntimeError("Hardware toggle failed")
        finally:
            # Never assume an accepted write disappeared when an HTTP caller left.
            try:
                drained = await asyncio.gather(
                    *(finish(*item) for item in list(pending.values())),
                    return_exceptions=True,
                )
                unresolved = any(isinstance(item, BaseException) for item in drained)
                report["unresolved_before_restoration"] = unresolved
                if args.allow_switch:
                    try:
                        value, _ = await read()
                    except (httpx.HTTPError, RuntimeError):
                        value = None
                    if unresolved or value != initial:
                        # Ordered behind earlier accepted work by the same backend.
                        result = await finish(
                            *(await submit("on" if initial else "off"))
                        )
                        report["restoration_command"] = result
                    value, _ = await read()
                    report["restored"] = value == initial
                    if not report["restored"]:
                        raise RuntimeError(
                            "Starting state was not restored; inspect the device"
                        )
            finally:
                args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--device", required=True)
    parser.add_argument("--allow-switch", action="store_true")
    parser.add_argument("--reads", type=int, default=5)
    parser.add_argument("--output", type=Path, required=True)
    asyncio.run(measure(parser.parse_args()))
