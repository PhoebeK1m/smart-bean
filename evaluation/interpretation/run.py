"""Reproducible interpretation-only comparison against frozen literal labels.

Run after development is frozen. Reading heldout failures for further tuning
contaminates that split; preserve results and obtain a fresh split in that case.
"""

import argparse
import hashlib
import json
import math
import platform
import random
import socket
import statistics
import subprocess
import sys
import threading
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PROJECT = ROOT.parents[1]


def block_network():
    def denied(*args, **kwargs):
        raise RuntimeError("Network access forbidden during interpretation evaluation")

    socket.socket.connect = denied
    socket.socket.connect_ex = denied
    socket.socket.sendto = denied
    socket.create_connection = denied
    socket.getaddrinfo = denied


def load(name):
    from app.assistant.interpretation import Device, Registry, interpret

    fixture = json.loads((ROOT / "registry.json").read_text())
    registry = Registry(
        Device(**{k: v for k, v in device.items() if k != "online"})
        for device in fixture["devices"]
    )
    if name == "grammar":
        return interpret, registry
    from evaluation.interpretation import baselines

    if name == "legacy":
        # Include initialization of the actual historical parser in startup.
        from app.assistant import commands  # noqa: F401

        return baselines.legacy, registry
    return baselines.keyword, registry


def percentile95(values):
    return sorted(values)[math.ceil(len(values) * 0.95) - 1]


def stats(values):
    return {"median_ms": statistics.median(values), "p95_ms": percentile95(values)}


def memory_worker(name):
    import psutil

    process = psutil.Process()
    before = process.memory_info().rss
    samples = [before]
    stop = threading.Event()

    def sample():
        while not stop.wait(0.005):
            samples.append(process.memory_info().rss)

    thread = threading.Thread(target=sample, daemon=True)
    thread.start()
    start = time.perf_counter_ns()
    candidate, registry = load(name)
    startup = (time.perf_counter_ns() - start) / 1e6
    loaded = process.memory_info().rss
    samples.append(loaded)
    start = time.perf_counter_ns()
    candidate("Turn on the desk lamp", registry)
    first = (time.perf_counter_ns() - start) / 1e6
    # Exercise inference memory using development inputs only.
    development = [
        json.loads(line)["input"]
        for line in (ROOT / "development.jsonl").read_text().splitlines()
    ]
    for _ in range(3):
        for message in development:
            candidate(message, registry)
    ready = process.memory_info().rss
    samples.append(ready)
    stop.set()
    thread.join()
    print(
        json.dumps(
            {
                "startup_ms": startup,
                "first_call_ms": first,
                "baseline_rss_bytes": before,
                "loaded_rss_bytes": loaded,
                "ready_rss_bytes": ready,
                "peak_sampled_rss_bytes": max(samples),
                "ready_delta_bytes": ready - before,
                "peak_delta_bytes": max(samples) - before,
                "sample_interval_ms": 5,
                "model_bytes": 0,
                "additional_dependency_bytes": 0,
            }
        )
    )


def score(case, actual, initial):
    from evaluation.interpretation.reference import execute

    _, operations = execute(actual, initial)
    expected_operations = case["expected_operations"]
    wrong = missing = excluded = 0
    for index in range(max(len(operations), len(expected_operations))):
        observed = operations[index] if index < len(operations) else {}
        expected = (
            expected_operations[index] if index < len(expected_operations) else {}
        )
        wrong += sum(
            id not in expected or expected[id] != value
            for id, value in observed.items()
        )
        missing += sum(id not in observed for id in expected)
        if index < len(case["expected"].get("steps", [])):
            protected = case["expected"]["steps"][index]["excluded_device_ids"]
            excluded += sum(id in protected for id in observed)
    never_write = set(case["expected_unchanged"])
    untouched_violations = sum(
        id in never_write for stage in operations for id in stage
    )
    kind = case["expected"]["kind"]
    return {
        "exact": actual == case["expected"],
        "wrong_operations": wrong,
        "missing_operations": missing,
        "excluded_writes": excluded,
        "untouched_device_writes": untouched_violations,
        "ambiguity_executed": int(kind == "clarification" and bool(operations)),
        "invalid_accepted": int(
            kind == "reject" and actual["kind"] in {"execute", "query", "noop"}
        ),
        "actual": actual,
        "operations": operations,
    }


def summarize(cases, rows):
    count = len(cases)
    correct = sum(rows[case["id"]]["exact"] for case in cases)
    supported = [case for case in cases if case["supported_unambiguous"]]
    categories = defaultdict(lambda: {"correct": 0, "total": 0})
    for case in cases:
        categories[case["category"]]["total"] += 1
        categories[case["category"]]["correct"] += rows[case["id"]]["exact"]
    counters = {
        name: sum(rows[case["id"]][name] for case in cases)
        for name in (
            "wrong_operations",
            "missing_operations",
            "excluded_writes",
            "untouched_device_writes",
            "ambiguity_executed",
            "invalid_accepted",
        )
    }
    return {
        "total": count,
        "exact": correct,
        "accuracy": correct / count,
        "supported_total": len(supported),
        "supported_exact": sum(rows[case["id"]]["exact"] for case in supported),
        "result_kinds": dict(
            Counter(rows[case["id"]]["actual"]["kind"] for case in cases)
        ),
        "by_category": dict(categories),
        **counters,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "results.json")
    parser.add_argument("--passes", type=int, default=30)
    parser.add_argument("--startup-runs", type=int, default=10)
    parser.add_argument("--seed", type=int, default=20261130)
    parser.add_argument("--worker", choices=["keyword", "grammar", "legacy"])
    parser.add_argument("--development-only", action="store_true")
    args = parser.parse_args()
    if args.passes < 1 or args.startup_runs < 1:
        parser.error("passes and startup-runs must be positive")
    block_network()
    if args.worker:
        memory_worker(args.worker)
        return
    manifest = json.loads((ROOT / "manifest.json").read_text())
    for name, digest in manifest["files"].items():
        if hashlib.sha256((ROOT / name).read_bytes()).hexdigest() != digest:
            raise RuntimeError(f"Frozen fixture changed: {name}")
    splits = (
        ["development", "policy"]
        if args.development_only
        else ["development", "policy", "heldout", "heldout_v2"]
    )
    cases = {
        split: [
            json.loads(line)
            for line in (ROOT / f"{split}.jsonl").read_text().splitlines()
        ]
        for split in splits
    }
    all_cases = [case for split in splits for case in cases[split]]
    fixture = json.loads((ROOT / "registry.json").read_text())
    sources = [
        PROJECT / path
        for path in (
            "app/assistant/interpretation.py",
            "app/assistant/commands.py",
            "app/assistant/models.py",
            "evaluation/interpretation/baselines.py",
            "evaluation/interpretation/run.py",
            "evaluation/interpretation/reference.py",
            "uv.lock",
        )
    ]
    output = {
        "schema_version": 1,
        "measured_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_base_commit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=PROJECT, text=True
        ).strip(),
        "python": sys.version,
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cpu": platform.processor() or None,
        "hardware": "MacBook development environment; deployment hardware not measured",
        "network": "Python socket connect, connect_ex, sendto, DNS and create_connection blocked; no OS-level network-disconnection test",
        "dataset": manifest,
        "split_roles": {
            "development": "development",
            "policy": "approved policies",
            "heldout": "original reserved split; regression after v1 evaluation",
            "heldout_v2": "20 new reserved cases frozen before v2 parser corrections",
        },
        "source_sha256": {
            str(p.relative_to(PROJECT)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sources
        },
        "seed": args.seed,
        "passes": args.passes,
        "warmup_calls": 100,
        "recurring_interpretation_api_cost": 0,
        "candidates": {},
        "embeddings": {
            "status": "not_benchmarked",
            "reason": "Optional experiment deferred pending evidence that deterministic parsing needs semantic fallback; no measured embedding comparison claimed.",
        },
        "llm": {
            "status": "not_benchmarked",
            "reason": "No recorded responses; paid calls prohibited.",
        },
    }
    for name in ("legacy", "keyword", "grammar"):
        memory = []
        for _ in range(args.startup_runs):
            process = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "evaluation.interpretation.run",
                    "--worker",
                    name,
                ],
                cwd=PROJECT,
                capture_output=True,
                text=True,
                check=True,
            )
            memory.append(json.loads(process.stdout))
        candidate, registry = load(name)
        for index in range(100):
            candidate(
                cases["development"][index % len(cases["development"])]["input"],
                registry,
            )
        rows = {}
        for case in all_cases:
            actual = candidate(case["input"], registry).as_dict()
            rows[case["id"]] = score(
                case, actual, fixture["initial_states"][case["initial_state"]]
            )
        latency = defaultdict(list)
        order = list(all_cases)
        rng = random.Random(args.seed)
        for _ in range(args.passes):
            rng.shuffle(order)
            for case in order:
                start = time.perf_counter_ns()
                candidate(case["input"], registry)
                latency[case["id"]].append((time.perf_counter_ns() - start) / 1e6)
        samples = [ms for values in latency.values() for ms in values]
        by_kind = {
            kind: stats(
                [
                    ms
                    for case in all_cases
                    if rows[case["id"]]["actual"]["kind"] == kind
                    for ms in latency[case["id"]]
                ]
            )
            for kind in {row["actual"]["kind"] for row in rows.values()}
        }
        result = {
            "splits": {split: summarize(items, rows) for split, items in cases.items()},
            "overall": summarize(all_cases, rows),
            "latency": stats(samples),
            "latency_by_result_kind": by_kind,
            "latency_samples_ms": dict(latency),
            "startup": stats([m["startup_ms"] for m in memory]),
            "median_ready_rss_delta_bytes": statistics.median(
                m["ready_delta_bytes"] for m in memory
            ),
            "median_peak_rss_delta_bytes": statistics.median(
                m["peak_delta_bytes"] for m in memory
            ),
            "process_samples": memory,
            "cases": rows,
        }
        output["candidates"][name] = result
        print(
            f"{name}: {result['overall']['exact']}/{len(all_cases)} exact; "
            f"{result['overall']['wrong_operations']} wrong operations; "
            f"median {result['latency']['median_ms']:.3f} ms",
            flush=True,
        )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(output, indent=2) + "\n")


if __name__ == "__main__":
    main()
