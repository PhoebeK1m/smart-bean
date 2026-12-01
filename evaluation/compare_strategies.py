"""Reproducible simulated HTTP comparison; writes raw measurements outside git."""

import argparse
import asyncio
import hashlib
import json
import platform
import statistics
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic

import httpx
from fastapi import FastAPI

from evaluation.experiment_api import ExperimentSession, router
from evaluation.strategies import StrategyLab

ROOT = Path(__file__).resolve().parents[1]
VARIANTS = [("baseline", 0), ("fresh", 0), ("desired", 0)] + [
    ("coalesce", ms) for ms in (0, 25, 50, 100)
]


def distribution(values):
    values = sorted(values)
    return {
        "median": statistics.median(values),
        "p95": values[max(0, (95 * len(values) + 99) // 100 - 1)],
        "max": max(values),
    }


async def trial(strategy, window, scenario, delays):
    lab = StrategyLab(strategy, window, **delays)
    await lab.initialize()
    application = FastAPI()
    application.state.experiments = ExperimentSession()
    application.state.experiments.lab = lab
    application.include_router(router)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(application), base_url="http://bean"
        ) as client:

            async def send(action, index):
                await asyncio.sleep(index * scenario.get("spacing_ms", 0) / 1000)
                began = monotonic()
                response = await client.post(
                    "/api/experiments/commands",
                    json={"device_ids": ["desk"], "action": action},
                )
                response.raise_for_status()
                return response.json(), (monotonic() - began) * 1000

            receipts = await asyncio.gather(
                *(
                    send(action, index)
                    for index, action in enumerate(
                        scenario["actions"] * scenario["repeat"]
                    )
                )
            )
            records = await asyncio.gather(
                *(lab.wait(receipt["id"]) for receipt, _ in receipts)
            )
        snapshot = lab.snapshot()
        assert lab.devices["desk"].physical is scenario["final"], scenario["name"]
        assert all(record["status"] in {"completed", "coalesced"} for record in records)
        if strategy == "coalesce" and window > 0 and not scenario.get("spacing_ms"):
            assert snapshot["metrics"]["applied_writes"] == scenario["ideal_writes"]
        return {
            "scenario": scenario["name"],
            "strategy": strategy,
            "window_ms": window,
            "correct": True,
            **snapshot["metrics"],
            "batches": len(snapshot["batches"]),
            "acceptance_handler_ms": distribution(
                [r["acceptance_ms"] for r in records]
            ),
            "acceptance_asgi_roundtrip_ms": distribution(
                [elapsed for _, elapsed in receipts]
            ),
            "completion_ms": distribution([r["completion_ms"] for r in records]),
            "commands": records,
            "io_events": list(lab.devices["desk"].events),
        }
    finally:
        await lab.close()


async def main(args):
    scenarios = json.loads(
        (ROOT / "tests/fixtures/strategy_scenarios.json").read_text()
    )
    scenarios.append(
        {
            "name": "ten_toggles_spaced_10ms",
            "actions": ["toggle"],
            "repeat": 10,
            "spacing_ms": 10,
            "final": False,
            "ideal_writes": 0,
        }
    )
    if args.scenario:
        scenarios = [s for s in scenarios if s["name"] in args.scenario]
    delays = {
        "read_ms": args.read_ms,
        "write_ms": args.write_ms,
        "confirm_ms": args.confirm_ms,
    }
    report = {
        "kind": "simulation; in-process ASGI HTTP, no socket transport",
        "date": datetime.now(UTC).isoformat(),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "profile": delays,
        "repetitions": args.repetitions,
        "source_sha256": {
            path: hashlib.sha256((ROOT / path).read_bytes()).hexdigest()
            for path in (
                "evaluation/strategies.py",
                "evaluation/experiment_device.py",
                "evaluation/experiment_api.py",
                "evaluation/compare_strategies.py",
                "app/devices/manager.py",
                "app/devices/scheduler.py",
                "tests/fixtures/strategy_scenarios.json",
            )
        },
        "trials": [],
    }
    for strategy, window in VARIANTS:
        for scenario in scenarios:
            for repetition in range(args.repetitions):
                result = await trial(strategy, window, scenario, delays)
                result["repetition"] = repetition + 1
                report["trials"].append(result)
            print(
                f"{strategy}/{window} {scenario['name']}: {result['confirmed_convergence_ms']:.1f} ms, {result['reads']} reads, {result['applied_writes']} writes",
                flush=True,
            )
        args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(f"Saved {len(report['trials'])} trials to {args.output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repetitions", type=int, default=3)
    parser.add_argument("--read-ms", type=float, default=5)
    parser.add_argument("--write-ms", type=float, default=10)
    parser.add_argument("--confirm-ms", type=float, default=5)
    parser.add_argument("--scenario", action="append")
    parser.add_argument("--output", type=Path, required=True)
    asyncio.run(main(parser.parse_args()))
