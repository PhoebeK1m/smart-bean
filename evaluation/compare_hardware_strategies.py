"""Matched ordered/coalesced Tuya and simulation trials, isolated from production."""

import argparse
import asyncio
import hashlib
import json
import platform
import random
import statistics
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic, time

import httpx
from fastapi import FastAPI

from app.devices.manager import _build_device, load_device_configs
from evaluation.experiment_api import ExperimentSession, router
from evaluation.experiment_device import ExperimentDevice, io_owner
from evaluation.strategies import StrategyLab

ROOT = Path(__file__).resolve().parents[1]


class ObservedDevice(ExperimentDevice):
    """Record adapter calls and observations; never infer physical truth from ACKs."""

    def __init__(self, delegate):
        super().__init__(delegate.id, delegate.room)
        self.delegate = delegate
        self.last_observed = None

    async def get_state(self):
        confirmation = self.confirm_next
        self.confirm_next = False
        started = monotonic()
        state = await self.delegate.get_state()
        self.reads += 1
        self.confirmations += int(confirmation)
        self.events.append(
            {
                "kind": "confirmation" if confirmation else "read",
                "owner": io_owner.get(),
                "started_at": started,
                "finished_at": monotonic(),
                "on": state.on,
                "online": state.online,
            }
        )
        self.last_observed = state.on if state.online else None
        if self.on_read:
            self.on_read(self.id, state, confirmation)
        return state

    async def _write(self, value):
        self.write_attempts += 1
        started = monotonic()
        if self.on_write:
            self.on_write(self.id, value)
        try:
            state = await (
                self.delegate.turn_on() if value else self.delegate.turn_off()
            )
            self.confirm_next = state.online
            return state
        finally:
            self.events.append(
                {
                    "kind": "write",
                    "owner": io_owner.get(),
                    "started_at": started,
                    "finished_at": monotonic(),
                    "target": value,
                }
            )


def spread(values):
    return {
        "n": len(values),
        "median": statistics.median(values),
        "min": min(values),
        "max": max(values),
        "stdev": statistics.stdev(values) if len(values) > 1 else 0,
    }


async def set_verified(device, value):
    state = await device.get_state()
    if not state.online or state.on != value:
        await (device.turn_on() if value else device.turn_off())
    state = await device.get_state()
    if not state.online or state.on is not value:
        raise RuntimeError("Setup/restoration state could not be verified")


async def trial(device, strategy, window, count, initial, cooldown):
    await asyncio.sleep(cooldown)
    await set_verified(device, initial)
    await asyncio.sleep(cooldown)
    lab = StrategyLab(
        strategy, window, initial={device.id: initial}, rooms={device.id: device.room}
    )
    lab.devices = {device.id: device}
    lab.manager._devices = lab.devices
    device.on_read, device.on_write = lab._trace_read, lab._trace_write
    try:
        await lab.initialize()
        if lab.manager.get_state(device.id).on is not initial:
            raise RuntimeError("Initial state changed before trial")
        app = FastAPI()
        app.state.experiments = ExperimentSession()
        app.state.experiments.lab = lab
        app.include_router(router)
        anchor = {"monotonic": monotonic(), "unix": time()}
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://bean"
        ) as client:
            gate = asyncio.Event()

            async def send():
                await gate.wait()
                began = monotonic()
                response = await client.post(
                    "/api/experiments/commands",
                    json={"device_ids": [device.id], "action": "toggle"},
                )
                response.raise_for_status()
                return {
                    "receipt": response.json(),
                    "submitted_at": began,
                    "accepted_response_at": monotonic(),
                }

            tasks = [asyncio.create_task(send()) for _ in range(count)]
            gate.set()
            receipts = await asyncio.gather(*tasks)
            records = await asyncio.gather(
                *(lab.wait(r["receipt"]["id"]) for r in receipts)
            )
        events = list(device.events)
        # Reads establish observed changes; write acknowledgements alone do not.
        previous, transitions = initial, 0
        for event in events:
            if (
                event["kind"] in {"read", "confirmation"}
                and event.get("on") is not None
            ):
                transitions += event["on"] != previous
                previous = event["on"]
        final = await device.get_state()
        return {
            "strategy": "ordered" if strategy == "baseline" else strategy,
            "window_ms": window,
            "toggles": count,
            "initial": initial,
            "final": final.on,
            "expected_final": initial ^ bool(count % 2),
            "correct": final.online
            and final.on == (initial ^ bool(count % 2))
            and all(r["status"] in {"completed", "coalesced"} for r in records),
            "total_completion_ms": (
                max(r["finished_at"] for r in records)
                - min(r["submitted_at"] for r in receipts)
            )
            * 1000,
            "acceptance_ms": [
                (r["accepted_response_at"] - r["submitted_at"]) * 1000 for r in receipts
            ],
            "write_attempts": sum(e["kind"] == "write" for e in events),
            "confirmed_state_transitions": transitions,
            "clock_anchor": anchor,
            "commands": records,
            "receipts": receipts,
            "batches": list(lab.batches.values()),
            "io_events": events,
            "final_observation": list(device.events)[-1],
        }
    finally:
        await lab.close()
        device.on_read = device.on_write = None


def summaries(trials):
    rows = []
    keys = sorted(
        {
            (t["environment"], t["strategy"], t["window_ms"], t["toggles"])
            for t in trials
        }
    )
    for environment, strategy, window, count in keys:
        selected = [
            t
            for t in trials
            if (t["environment"], t["strategy"], t["window_ms"], t["toggles"])
            == (environment, strategy, window, count)
        ]
        row = {
            "environment": environment,
            "strategy": strategy,
            "window_ms": window,
            "toggles": count,
            "successful_trials": sum(t["correct"] for t in selected),
        }
        for metric in (
            "total_completion_ms",
            "write_attempts",
            "confirmed_state_transitions",
        ):
            row[metric] = spread([t[metric] for t in selected])
        row["acceptance_ms"] = spread([v for t in selected for v in t["acceptance_ms"]])
        row["write_reduction_vs_ordered"] = 1 - row["write_attempts"]["median"] / count
        rows.append(row)
    return rows


async def run(args):
    files = [
        "evaluation/compare_hardware_strategies.py",
        "evaluation/strategies.py",
        "evaluation/experiment_device.py",
        "evaluation/experiment_api.py",
        "app/devices/manager.py",
        "app/devices/scheduler.py",
        "app/devices/tuya.py",
    ]
    report = {
        "date": datetime.now(UTC).isoformat(),
        "implementation_commit": (
            await asyncio.to_thread(
                subprocess.check_output, ["git", "rev-parse", "HEAD"], text=True
            )
        ).strip(),
        "source_sha256": {
            p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest() for p in files
        },
        "python": platform.python_version(),
        "arguments": vars(args) | {"output": str(args.output)},
        "measurement_contract": "In-process ASGI receipt latency; completion includes queue, execution and confirmation. Writes count adapter calls, not packets/internal TinyTuya retransmissions. Transitions count changes between device status observations, not optical measurements. Setup and final audit reads excluded. No experiment background polling. Monotonic timestamps mapped approximately to UTC by clock_anchor.",
        "trials": [],
        "restored": None,
    }
    device = None
    original = None

    def save():
        report["summary"] = summaries(report["trials"])
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n")

    try:
        if args.hardware:
            entries = [
                e
                for e in load_device_configs()
                if e["id"] == args.device
                and e["type"] == "tuya"
                and not e.get("disabled")
            ]
            if len(entries) != 1:
                raise ValueError("Select one enabled Tuya device")
            device = ObservedDevice(_build_device(entries[0]))
            state = await device.get_state()
            if not state.online or state.on is None:
                raise RuntimeError("Tuya initial state unavailable; no trials started")
            original = state.on
            report["original_state"] = original
        initial = original if original is not None else False
        report["trial_initial_state"] = initial
        schedule = [
            (rep, count, strategy, window)
            for rep in range(1, args.repetitions + 1)
            for count in (2, 3, 4, 5)
            for strategy, window in [("baseline", 0)]
            + [("coalesce", w) for w in (0, 25, 50, 100)]
        ]
        random.Random(args.seed).shuffle(schedule)
        for environment in (["hardware"] if args.hardware else []) + ["simulation"]:
            for rep, count, strategy, window in schedule:
                target = (
                    device
                    if environment == "hardware"
                    else ExperimentDevice(
                        args.device,
                        "Experiment",
                        initial,
                        read_ms=5,
                        write_ms=10,
                        confirm_ms=5,
                    )
                )
                result = await trial(
                    target,
                    strategy,
                    window,
                    count,
                    initial,
                    args.cooldown if environment == "hardware" else 0,
                )
                result.update(
                    environment=environment,
                    repetition=rep,
                    trial_index=len(report["trials"]) + 1,
                )
                report["trials"].append(result)
                save()
                print(
                    f'{environment} {rep=} {count=} {strategy}/{window}: {result["total_completion_ms"]:.1f} ms, {result["write_attempts"]} writes, {result["confirmed_state_transitions"]} transitions, {result["correct"]=}',
                    flush=True,
                )
                if not result["correct"]:
                    raise RuntimeError("Trial failed; stopping and restoring")
    except BaseException as error:
        report["error"] = type(error).__name__ + ": " + str(error)
        raise
    finally:
        try:
            if device is not None and original is not None:
                await asyncio.sleep(args.cooldown)
                await set_verified(device, original)
                report["restored"] = True
        except BaseException as error:
            report["restored"] = False
            report["restoration_error"] = str(error)
            raise
        finally:
            save()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--hardware", action="store_true", help="Authorize switching the selected light"
    )
    parser.add_argument("--device", default="light")
    parser.add_argument("--repetitions", type=int, default=5)
    parser.add_argument("--cooldown", type=float, default=3)
    parser.add_argument("--seed", type=int, default=20261130)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.repetitions < 2 or args.cooldown < 1:
        parser.error(
            "Use at least two repetitions and a cooldown of at least one second"
        )
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
