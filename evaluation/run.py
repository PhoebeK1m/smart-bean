"""Run with uv run python -m evaluation.run; all inputs are synthetic."""

import argparse
import asyncio
import hashlib
import json
import platform
import random
import statistics
import subprocess
import time
from pathlib import Path

from app.devices.manager import DeviceManager
from evaluation.reference import PowerCommand, Reference
from evaluation.simulated import SimulatedDevice


def make_manager(initial, rooms, seed=0, **delays):
    manager = DeviceManager(
        [
            {"id": id, "name": id, "type": "mock", "room": rooms[id], "initial_on": on}
            for id, on in initial.items()
        ]
    )
    for index, (id, on) in enumerate(initial.items()):
        manager._devices[id] = SimulatedDevice(
            id, rooms[id], on, seed=seed + index, **delays
        )
    return manager


def workload(seed, count):
    rng = random.Random(seed)
    initial = {f"d{i}": bool(rng.getrandbits(1)) for i in range(8)}
    rooms = {id: f"r{i // 2}" for i, id in enumerate(initial)}
    commands = []
    for _ in range(count):
        action = rng.choice(["on", "off", "toggle"])
        scope = rng.randrange(3)
        if scope == 0:
            commands.append(PowerCommand(action, (rng.choice(list(initial)),)))
        elif scope == 1:
            commands.append(
                PowerCommand(action, room=rng.choice(sorted(set(rooms.values()))))
            )
        else:
            commands.append(
                PowerCommand(
                    action, tuple(rng.sample(list(initial), rng.randint(2, 8)))
                )
            )
    return initial, rooms, commands


async def compare(seed, count=100, max_delay=0.0):
    initial, rooms, commands = workload(seed, count)
    reference = Reference(initial, rooms)
    expected = [reference.apply(command) for command in commands]
    manager = make_manager(initial, rooms, seed, max_delay=max_delay)
    await manager.refresh_all()
    handles = []
    try:
        async with asyncio.timeout(30):
            for command in commands:
                ids = (
                    manager.room_device_ids(command.room)
                    if command.room is not None
                    else list(command.device_ids)
                )
                handles.append(
                    manager.submit_command(
                        ids, command.action, room_toggle=command.room is not None
                    )
                )
            # Poll concurrently with the entire burst, exercising publication too.
            polling = asyncio.create_task(manager.refresh_all())
            records = await asyncio.gather(*(handle.wait() for handle in handles))
            await polling
        assert len({record.id for record in records}) == count
        assert [record.sequence for record in records] == list(range(1, count + 1))
        for record, expected_states in zip(records, expected):
            assert record.status == "completed", record.model_dump()
            assert {r.device_id: r.state.on for r in record.results} == expected_states
            assert all(
                r.status == "completed" and r.attempted and not r.uncertain
                for r in record.results
            )
        actual = {id: device.on for id, device in manager._devices.items()}
        cached = {state.id: state.on for state in manager.list_states()}
        writes = {id: device.writes for id, device in manager._devices.items()}
        assert actual == cached == reference.states
        # Exact per-device write sequence checks counts and conflicting ordering.
        assert writes == reference.writes
        return sum(len(values) for values in writes.values())
    except BaseException:
        print(f"REPRODUCE: seed={seed} burst={count} max_delay={max_delay}", flush=True)
        raise
    finally:
        await manager.stop_polling()


async def benchmark(repetitions=9):
    samples = {"serial_ms": [], "concurrent_ms": []}
    for _ in range(repetitions):
        for concurrent in (False, True):
            manager = make_manager(
                {"a": False, "b": False}, {"a": "A", "b": "B"}, write_delay=0.2
            )
            await manager.refresh_all()
            try:
                start = time.perf_counter()
                if concurrent:
                    handles = [manager.submit_command([id], "on") for id in ("a", "b")]
                    records = await asyncio.gather(
                        *(handle.wait() for handle in handles)
                    )
                else:
                    records = [
                        await manager.submit_command([id], "on").wait()
                        for id in ("a", "b")
                    ]
                elapsed = (time.perf_counter() - start) * 1000
                assert all(record.status == "completed" for record in records)
                assert all(state.on for state in manager.list_states())
                samples["concurrent_ms" if concurrent else "serial_ms"].append(elapsed)
            finally:
                await manager.stop_polling()
    samples["serial_median_ms"] = statistics.median(samples["serial_ms"])
    samples["concurrent_median_ms"] = statistics.median(samples["concurrent_ms"])
    assert samples["concurrent_median_ms"] <= 300, samples
    return samples


def source_hashes():
    paths = sorted(Path("app").rglob("*.py")) + sorted(Path("evaluation").glob("*.py"))
    return {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in paths}


async def main(args):
    result = {
        "commit": (
            await asyncio.to_thread(
                subprocess.check_output, ["git", "rev-parse", "HEAD"], text=True
            )
        ).strip(),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "seed_start": args.seed,
        "repetitions": args.repetitions,
        "burst": args.burst,
        "max_delay_seconds": args.max_delay,
        "source_sha256": source_hashes(),
    }
    started = time.perf_counter()
    writes = 0
    for index in range(args.repetitions):
        try:
            writes += await compare(args.seed + index, args.burst, args.max_delay)
        except Exception as exc:
            result.update(
                {
                    "passed_repetitions": index,
                    "failure_seed": args.seed + index,
                    "error_type": type(exc).__name__,
                }
            )
            if args.output:
                args.output.parent.mkdir(parents=True, exist_ok=True)
                args.output.write_text(json.dumps(result, indent=2) + "\n")
            raise
        if (index + 1) % 100 == 0:
            print(
                f"Reference agreement: {index + 1}/{args.repetitions} bursts",
                flush=True,
            )
    result.update(
        {
            "stress_seconds": time.perf_counter() - started,
            "accepted_commands": args.repetitions * args.burst,
            "physical_writes": writes,
            "reference_agreement": 1.0,
            "lost_commands": 0,
            "duplicate_writes": 0,
            "deadlocks": 0,
        }
    )
    if args.benchmark:
        result["benchmark"] = await benchmark(args.benchmark)
    encoded = json.dumps(result, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(encoded)
    print(
        json.dumps(
            {key: value for key, value in result.items() if key != "source_sha256"},
            indent=2,
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=20261130)
    parser.add_argument("--repetitions", type=int, default=1000)
    parser.add_argument("--burst", type=int, default=100)
    parser.add_argument("--max-delay", type=float, default=0.0002)
    parser.add_argument("--benchmark", type=int, default=9)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if (
        args.repetitions < 1
        or not 1 <= args.burst <= 256
        or args.max_delay < 0
        or args.benchmark < 0
    ):
        parser.error(
            "positive repetitions, burst 1..256, and nonnegative delays/benchmark required"
        )
    asyncio.run(main(args))
