"""Check saved submission evidence and current parser correctness, without timing.

Run: uv run --locked python scripts/audit_final_submission.py --output NEW.json
Never replace historical benchmark or hardware output with this verification.
"""

import argparse
import hashlib
import json
import statistics
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def read(path):
    return json.loads((ROOT / path).read_text())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    commit = git("rev-parse", "HEAD").decode().strip()
    checks = []

    def check_path(path, revision):
        git("ls-files", "--error-unmatch", path)
        git("cat-file", "-e", f"{revision}:{path}")
        checks.append(
            {
                "path": path,
                "commit": revision,
                "tracked": True,
                "exists_at_commit": True,
            }
        )

    for path in git("ls-tree", "-r", "--name-only", commit).decode().splitlines():
        if path.startswith(
            ("evaluation/", "tests/", "scripts/", "app/", "docs/")
        ) or path in {"README.md", "uv.lock", "config/devices.demo.json"}:
            check_path(path, commit)
    sources = []
    for path, revision in (
        ("evaluation/interpretation/results.json", "2fac4e8"),
        ("evaluation/results/concurrency.json", "098511c"),
        ("evaluation/results/strategy-experiments/tuya-matched.json", "fae8f29"),
    ):
        revision = git("rev-parse", revision).decode().strip()
        for source, expected in read(path)["source_sha256"].items():
            check_path(source, revision)
            actual = hashlib.sha256(git("show", f"{revision}:{source}")).hexdigest()
            assert actual == expected, source
            sources.append(
                {
                    "artifact": path,
                    "source": source,
                    "commit": revision,
                    "sha256": actual,
                }
            )

    corpus = {}
    base = "evaluation/interpretation/"
    for filename, expected in read(base + "manifest.json")["files"].items():
        content = (ROOT / base / filename).read_bytes()
        assert hashlib.sha256(content).hexdigest() == expected
        if filename.endswith(".jsonl"):
            corpus.update((c["id"], c) for c in map(json.loads, content.splitlines()))
    historical_parser = {}
    for name in (
        "results-v1.json",
        "results-v2-before-compatibility-fix.json",
        "results.json",
    ):
        data = read(base + name)
        candidates = {}
        for candidate, result in data["candidates"].items():
            rows = result["cases"]
            exact = sum(r["actual"] == corpus[id]["expected"] for id, r in rows.items())
            assert exact == result["overall"]["exact"]
            candidates[candidate] = {
                "exact": exact,
                "total": len(rows),
                "reserved": {
                    prefix: {
                        "exact": sum(
                            r["actual"] == corpus[id]["expected"]
                            for id, r in rows.items()
                            if id.startswith(prefix)
                        ),
                        "total": sum(id.startswith(prefix) for id in rows),
                    }
                    for prefix in ("H", "V")
                },
            }
        historical_parser[name] = candidates
    grammar = read(base + "results.json")["candidates"]["grammar"]
    latency = statistics.median(
        x for values in grammar["latency_samples_ms"].values() for x in values
    )
    assert latency == grammar["latency"]["median_ms"]
    assert all(
        r["operations"] == corpus[id]["expected_operations"]
        for id, r in grammar["cases"].items()
    )

    sys.path.insert(0, str(ROOT))
    from evaluation.interpretation.run import load, score

    interpret, registry = load("grammar")
    fixture = read(base + "registry.json")
    current = {
        id: score(
            case,
            interpret(case["input"], registry).as_dict(),
            fixture["initial_states"][case["initial_state"]],
        )
        for id, case in corpus.items()
    }
    assert len(current) == 104 and all(r["exact"] for r in current.values())

    hardware_base = "evaluation/results/strategy-experiments/"
    for filename, metadata in read(hardware_base + "tuya-matched-manifest.json")[
        "files"
    ].items():
        content = (ROOT / hardware_base / filename).read_bytes()
        assert hashlib.sha256(content).hexdigest() == metadata["sha256"]
        assert len(content) == metadata["bytes"]
    hardware = read(hardware_base + "tuya-matched.json")
    trials = hardware["trials"]
    counts = {
        environment: sum(t["environment"] == environment for t in trials)
        for environment in ("hardware", "simulation")
    }
    assert counts == {"hardware": 100, "simulation": 100}
    for trial in trials:
        previous, transitions = trial["initial"], 0
        for event in trial["io_events"]:
            if (
                event["kind"] in {"read", "confirmation"}
                and event.get("on") is not None
            ):
                transitions += event["on"] != previous
                previous = event["on"]
        expected = (
            trial["toggles"] if trial["strategy"] == "ordered" else trial["toggles"] % 2
        )
        assert transitions == trial["confirmed_state_transitions"] == expected
        assert trial["correct"] and trial["final"] == (
            trial["initial"] ^ bool(trial["toggles"] % 2)
        )
        duration = (
            max(c["finished_at"] for c in trial["commands"])
            - min(r["submitted_at"] for r in trial["receipts"])
        ) * 1000
        assert duration == trial["total_completion_ms"]
    summary = read(hardware_base + "tuya-matched-summary.json")["rows"]
    assert summary == hardware["summary"]
    for row in summary:
        selected = [
            t
            for t in trials
            if all(
                t[k] == row[k]
                for k in ("environment", "strategy", "window_ms", "toggles")
            )
        ]
        assert len(selected) == 5
        assert (
            statistics.median(t["total_completion_ms"] for t in selected)
            == row["total_completion_ms"]["median"]
        )
    concurrency = read("evaluation/results/concurrency.json")
    assert (
        concurrency["accepted_commands"]
        == concurrency["burst"] * concurrency["repetitions"]
        == 100000
    )
    assert concurrency["reference_agreement"] == 1
    for mode in ("serial", "concurrent"):
        assert (
            statistics.median(concurrency["benchmark"][mode + "_ms"])
            == concurrency["benchmark"][mode + "_median_ms"]
        )
    verification = read("evaluation/results/final-submission-verification.json")
    for record, passes in zip(verification["historical"], (4, 10), strict=True):
        assert record["counts"]["passed"] == passes
        poll = [
            c
            for c in record["cases"]
            if "test_poll_batch_cannot_overwrite_completed_command" in c["test"]
        ]
        assert len(poll) == 1 and poll[0]["status"] == (
            "failed" if passes == 4 else "passed"
        )
    result = {
        "checked_at_utc": datetime.now(UTC).isoformat(),
        "checkout_commit": commit,
        "kind": "Replacement verification record: saved-data audit and new untimed parser check; no hardware or performance rerun",
        "path_checks": checks,
        "matched_source_hashes": sources,
        "historical_parser_counts": historical_parser,
        "historical_parser_median_ms": latency,
        "historical_grammar_operations_equal_expected": True,
        "current_parser": {"exact": 104, "total": 104, "cases": current},
        "matched_trials": counts,
        "raw_transitions_and_completion_times_verified": True,
        "hardware_summary": summary,
        "hardware_restored": hardware["restored"],
        "stress": {
            k: concurrency[k]
            for k in (
                "commit",
                "accepted_commands",
                "reference_agreement",
                "seed_start",
                "repetitions",
                "burst",
            )
        },
        "benchmark": concurrency["benchmark"],
        "regression_record": "evaluation/results/final-submission-verification.json",
        "limitations": [
            "Original v1 benchmark runner is not preserved exactly.",
            "Stress output is aggregate; seeded generator is committed, but this audit did not rerun 100000 commands.",
            "This checks repository evidence, not the hyperlinks in any later edited PDF.",
        ],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n")
    print(
        f"Verified {len(checks)} path/revision pairs, {len(sources)} source hashes, saved measurements, and 104 current parser cases"
    )


if __name__ == "__main__":
    main()
