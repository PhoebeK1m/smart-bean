"""Extract graph data from saved results, checking counts against raw records.

No production imports, device access, inference, or new performance measurements.
Derived rates and counts are explicitly distinguished from recorded measurements.
"""

import argparse
import gzip
import hashlib
import json
import math
import statistics
import subprocess
from collections import Counter, defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT = "71fc658f543197b8ade559b24cf6a6e98c3bde91"
REPOSITORY = "https://github.com/PhoebeK1m/smart-bean"
PARSER = "evaluation/interpretation/"
STRATEGIES = "evaluation/results/strategy-experiments/"
SOURCES = {}


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def revision(ref):
    return git("rev-parse", ref).decode().strip()


def source(path):
    if path not in SOURCES:
        commit = git("log", "-1", "--format=%H", "--", path).decode().strip()
        assert commit, f"Evidence must be committed: {path}"
        data = (ROOT / path).read_bytes()
        assert data == git("show", f"{commit}:{path}"), (
            f"Uncommitted source change: {path}"
        )
        SOURCES[path] = {
            "path": path,
            "sha256": hashlib.sha256(data).hexdigest(),
            "artifact_commit": commit,
            "url": f"{REPOSITORY}/blob/{commit}/{path}",
            "tracked_and_matches_commit": True,
        }
    return path


def read(path):
    source(path)
    data = (ROOT / path).read_bytes()
    return json.loads(gzip.decompress(data) if path.endswith(".gz") else data)


def counts(summary):
    return {
        **summary,
        "correct": summary["exact"],
        "incorrect": summary["total"] - summary["exact"],
        "percent_correct": summary["exact"] / summary["total"] * 100,
        "percent_incorrect": (summary["total"] - summary["exact"])
        / summary["total"]
        * 100,
    }


def provenance(record, candidate):
    commit = revision(candidate)
    checks = {}
    for path, digest in record.get("source_sha256", {}).items():
        blob = subprocess.run(
            ["git", "show", f"{commit}:{path}"], cwd=ROOT, capture_output=True
        )
        checks[path] = {
            "recorded_sha256": digest,
            "matches_candidate_commit": blob.returncode == 0
            and hashlib.sha256(blob.stdout).hexdigest() == digest,
        }
    complete = bool(checks) and all(
        v["matches_candidate_commit"] for v in checks.values()
    )
    return {
        "recorded_base_commit": record.get("source_base_commit", record.get("commit")),
        "candidate_committed_source": commit,
        "all_recorded_sources_match": complete,
        "evaluated_source_commit": commit if complete else None,
        "source_checks": checks,
        "meaning": "A base commit is not the measured working tree. Null evaluated_source_commit means no complete exact match is established here.",
    }


def graph(sources, fields, takeaway, limitations, **data):
    return {
        "sources": [source(p) for p in sources],
        "source_fields": fields,
        "takeaway": takeaway,
        "limitations": limitations,
        **data,
    }


def build():
    fixtures = {}
    for split in ("development", "policy", "heldout", "heldout_v2"):
        path = source(f"{PARSER}{split}.jsonl")
        fixtures.update(
            {
                c["id"]: {**c, "split": split}
                for c in map(json.loads, (ROOT / path).read_text().splitlines())
            }
        )
    runs = {
        label: read(PARSER + filename)
        for label, filename in (
            ("v1", "results-v1.json"),
            ("v2_first", "results-v2-before-compatibility-fix.json"),
            ("final", "results.json"),
        )
    }
    final = runs["final"]
    # Cross-check saved summaries against per-case results and frozen categories.
    for run in runs.values():
        for candidate in run["candidates"].values():
            rows = candidate["cases"]
            assert candidate["overall"]["exact"] == sum(
                r["exact"] for r in rows.values()
            )
            assert candidate["overall"]["total"] == len(rows)
            for category, score in candidate["overall"]["by_category"].items():
                subset = [
                    r for id, r in rows.items() if fixtures[id]["category"] == category
                ]
                assert score == {
                    "correct": sum(r["exact"] for r in subset),
                    "total": len(subset),
                }
            for key in (
                "wrong_operations",
                "missing_operations",
                "excluded_writes",
                "untouched_device_writes",
                "ambiguity_executed",
                "invalid_accepted",
            ):
                assert candidate["overall"][key] == sum(r[key] for r in rows.values())
            samples = [
                v for values in candidate["latency_samples_ms"].values() for v in values
            ]
            assert len(samples) == len(rows) * run["passes"]
            assert statistics.median(samples) == candidate["latency"]["median_ms"]
            assert (
                sorted(samples)[math.ceil(len(samples) * 0.95) - 1]
                == candidate["latency"]["p95_ms"]
            )
            for split, score in candidate["splits"].items():
                subset = [r for id, r in rows.items() if fixtures[id]["split"] == split]
                assert len(subset) == score["total"]
                assert sum(r["exact"] for r in subset) == score["exact"]
    env = {
        key: final[key]
        for key in ("python", "platform", "machine", "cpu", "hardware", "network")
    }
    parser_provenance = provenance(final, "2fac4e8")
    assert parser_provenance["all_recorded_sources_match"]
    accuracy = []
    categories = []
    performance = []
    for name, candidate in final["candidates"].items():
        accuracy.append(
            {
                "approach": name,
                **counts(candidate["overall"]),
                "splits": {s: counts(v) for s, v in candidate["splits"].items()},
                "cases_with_unintended_operations": sum(
                    r["wrong_operations"] > 0 for r in candidate["cases"].values()
                ),
            }
        )
        for label, score in candidate["overall"]["by_category"].items():
            categories.append(
                {
                    "approach": name,
                    "category": label,
                    **score,
                    "incorrect": score["total"] - score["correct"],
                    "percent_correct": score["correct"] / score["total"] * 100,
                }
            )
        performance.append(
            {
                "approach": name,
                "timed_samples": candidate["overall"]["total"] * final["passes"],
                "passes": final["passes"],
                "warmup_calls": final["warmup_calls"],
                "startup_process_repetitions": len(candidate["process_samples"]),
                **{
                    key: candidate[key]
                    for key in (
                        "latency",
                        "latency_by_result_kind",
                        "latency_samples_ms",
                        "startup",
                        "median_ready_rss_delta_bytes",
                        "median_peak_rss_delta_bytes",
                        "process_samples",
                    )
                },
            }
        )
    improvement = []
    raw_historical_performance = []
    for label, run in runs.items():
        for split, score in run["candidates"]["grammar"]["splits"].items():
            improvement.append(
                {
                    "run": label,
                    "split": split,
                    "measured_at_utc": run["measured_at_utc"],
                    **counts(score),
                }
            )
        raw_historical_performance.append(
            {
                "run": label,
                "measured_at_utc": run["measured_at_utc"],
                "provenance": provenance(run, "2fac4e8"),
                "candidates": {
                    name: {
                        key: c[key]
                        for key in (
                            "latency",
                            "latency_samples_ms",
                            "startup",
                            "process_samples",
                        )
                    }
                    for name, c in run["candidates"].items()
                },
            }
        )
    failures = [
        {
            "id": id,
            "fixture": fixtures[id],
            "initial": runs["v1"]["candidates"]["grammar"]["cases"][id],
            "corrected": final["candidates"]["grammar"]["cases"][id],
        }
        for id in ("H008", "H013")
    ]
    # Validate the preserved v1 reconstruction; no historical commit is invented.
    parser_path = "app/assistant/interpretation.py"
    patch_path = source(PARSER + "v1-to-v2.patch")
    final_parser = git("show", f"2fac4e8:{parser_path}")
    with TemporaryDirectory(prefix="bean-parser-source-") as directory:
        target = Path(directory) / parser_path
        target.parent.mkdir(parents=True)
        target.write_bytes(final_parser)
        subprocess.run(
            ["patch", "-R", "-p1", "-i", str(ROOT / patch_path)],
            cwd=directory,
            capture_output=True,
            check=True,
        )
        assert (
            hashlib.sha256(target.read_bytes()).hexdigest()
            == runs["v1"]["source_sha256"][parser_path]
        )
    precompat = final_parser.replace(
        b'if quantified and text in CATEGORIES and text not in {"device", "devices"}:',
        b"if quantified and text in CATEGORIES:",
    )
    assert (
        hashlib.sha256(precompat).hexdigest()
        == runs["v2_first"]["source_sha256"][parser_path]
    )

    manifest = read(STRATEGIES + "manifest.json")
    for name, hashes in manifest.items():
        path = source(STRATEGIES + name)
        data = (ROOT / path).read_bytes()
        assert hashlib.sha256(data).hexdigest() == hashes["sha256"]
        if "uncompressed_sha256" in hashes:
            assert (
                hashlib.sha256(gzip.decompress(data)).hexdigest()
                == hashes["uncompressed_sha256"]
            )
    scenarios = {s["name"]: s for s in read("tests/fixtures/strategy_scenarios.json")}
    scenarios["ten_toggles_spaced_10ms"] = {
        "name": "ten_toggles_spaced_10ms",
        "actions": ["toggle"],
        "repeat": 10,
        "spacing_ms": 10,
        "final": False,
    }
    profiles, trial_rows = [], []
    for profile in ("fast", "demo"):
        full = read(f"{STRATEGIES}simulation-{profile}.json.gz")
        summary = read(f"{STRATEGIES}simulation-{profile}.json")
        assert len(full["trials"]) == len(summary["trials"])
        profiles.append(
            {
                "profile": profile,
                **{
                    k: full[k]
                    for k in (
                        "kind",
                        "date",
                        "python",
                        "platform",
                        "profile",
                        "repetitions",
                    )
                },
                "profile_name": profile,
                "provenance": provenance(full, "ce52439"),
                "trial_count": len(full["trials"]),
            }
        )
        for index, (trial, compact) in enumerate(
            zip(full["trials"], summary["trials"], strict=True)
        ):
            assert {
                k: v for k, v in trial.items() if k not in ("commands", "io_events")
            } == compact
            commands = sorted(trial["commands"], key=lambda r: r["sequence"])
            scenario = scenarios[trial["scenario"]]
            assert len(commands) == len(scenario["actions"]) * scenario["repeat"]
            writes = [
                e for e in trial["io_events"] if e["kind"] == "write" and e["applied"]
            ]
            assert len(writes) == trial["applied_writes"]
            expected = False
            expected_states = []
            for command in commands:
                expected = (
                    not expected
                    if command["action"] == "toggle"
                    else command["action"] == "on"
                )
                expected_states.append(expected)
            logical = [r["logical_after"]["desk"] for r in commands]
            assert logical == expected_states
            actual_states = [e["target"] for e in writes]
            physical_final = actual_states[-1] if actual_states else False
            assert physical_final == expected == scenario["final"] and trial["correct"]
            flips = sum(a != b for a, b in zip([False] + actual_states, actual_states))
            logical_flips = sum(a != b for a, b in zip([False] + logical, logical))
            elapsed = trial["confirmed_convergence_ms"]
            trial_rows.append(
                {
                    "profile": profile,
                    "source_trial_index": index,
                    **compact,
                    "command_count": len(commands),
                    "initial_on": False,
                    "expected_final_on": expected,
                    "observed_final_on_from_write_trace": physical_final,
                    "logical_state_changes": logical_flips,
                    "simulated_physical_state_changes": flips,
                    "individual_action_target_sequence_preserved": actual_states
                    == expected_states,
                    "logical_after_sequence": logical,
                    "physical_write_target_sequence": actual_states,
                    "command_status_counts": dict(
                        Counter(r["status"] for r in commands)
                    ),
                    "derived_commands_per_second": len(commands) * 1000 / elapsed,
                    "derived_writes_per_second": len(writes) * 1000 / elapsed,
                    "command_timings": [
                        {
                            key: r[key]
                            for key in (
                                "sequence",
                                "action",
                                "status",
                                "accepted_at",
                                "started_at",
                                "finished_at",
                                "acceptance_ms",
                                "completion_ms",
                                "physical_execution",
                            )
                        }
                        for r in commands
                    ],
                    "io_events": trial["io_events"],
                }
            )
    grouped = defaultdict(list)
    for row in trial_rows:
        grouped[
            (row["profile"], row["strategy"], row["window_ms"], row["scenario"])
        ].append(row)
    strategy_summary = []
    for (profile, strategy, window, scenario), rows in grouped.items():
        strategy_summary.append(
            {
                "profile": profile,
                "strategy": strategy,
                "window_ms": window,
                "scenario": scenario,
                "repetitions": len(rows),
                "correct_trials": sum(r["correct"] for r in rows),
                "command_count_each": rows[0]["command_count"],
                "median_convergence_ms": statistics.median(
                    r["confirmed_convergence_ms"] for r in rows
                ),
                "convergence_samples_ms": [r["confirmed_convergence_ms"] for r in rows],
                "applied_writes_each": [r["applied_writes"] for r in rows],
                "reads_each": [r["reads"] for r in rows],
                "logical_changes_each": [r["logical_state_changes"] for r in rows],
                "physical_changes_each": [
                    r["simulated_physical_state_changes"] for r in rows
                ],
                "individual_actions_preserved_each": [
                    r["individual_action_target_sequence_preserved"] for r in rows
                ],
            }
        )
    hardware = [
        {
            "trial": label,
            **read(STRATEGIES + f"hardware-{label}.json"),
            "evaluated_source_commit": None,
            "environment": "One real Tuya device through the already-running local Bean backend; exact backend revision, device model and host specification not recorded",
        }
        for label in ("first", "repeat")
    ]
    for trial in hardware:
        assert len(trial["commands"]) == 4 and trial["restored"] is True
        assert all(r["status"] == "completed" for r in trial["commands"])
        assert all(r["started_at"] is None for r in trial["commands"])
    concurrency_path = "evaluation/results/concurrency.json"
    concurrency = read(concurrency_path)
    for label in ("serial", "concurrent"):
        assert (
            statistics.median(concurrency["benchmark"][f"{label}_ms"])
            == concurrency["benchmark"][f"{label}_median_ms"]
        )
    verification_path = "evaluation/results/submission-verification.json"
    verification = read(verification_path)
    for r, failed in zip(verification["historical"], (6, 0), strict=True):
        assert r["counts"]["failed"] == failed and r["counts"]["passed"] == 10 - failed
    plots = {}
    plots["1_parser_accuracy"] = graph(
        [PARSER + "results.json"],
        ["candidates.*.overall", "candidates.*.splits", "candidates.*.cases"],
        "The grammar exactly matched 104/104 synthetic labels; the total includes development and regression cases.",
        [
            "Exact match includes clarification/rejection reasons; safe refusal can fail this metric.",
            "No embedding or LLM measurements exist.",
            "No independently authored blind holdout exists.",
        ],
        evaluated_source_commit=revision("2fac4e8"),
        environment=env,
        unit="cases and percent",
        approaches=accuracy,
    )
    plots["2_category_accuracy"] = graph(
        [PARSER + "results.json"],
        ["candidates.*.overall.by_category"],
        "Coverage differs by category; show denominators, especially the single basic case.",
        [
            "Categories are the original fixture labels, not post-hoc regrouping.",
            "All 104 cases include development/policy/regression data.",
        ],
        evaluated_source_commit=revision("2fac4e8"),
        environment=env,
        unit="cases and percent",
        rows=categories,
    )
    plots["3_parser_performance"] = graph(
        [PARSER + "results.json"],
        ["candidates.*.latency_samples_ms", "candidates.*.process_samples"],
        "Grammar median 0.041875 ms and P95 0.100792 ms on this development machine.",
        [
            "104 cases x 30 passes = 3120 timed samples per approach, not 3120 independent commands.",
            "Inference excludes speech, HTTP, registry extraction, scheduling and physical I/O.",
            "RSS deltas include fixture/registry and measurement overhead; 5 ms sampling can miss short peaks.",
            "CPU utilization, energy and Windows deployment performance were not measured.",
        ],
        evaluated_source_commit=revision("2fac4e8"),
        environment=env,
        units={"time": "ms", "memory": "bytes"},
        approaches=performance,
    )
    plots["4_parser_improvement"] = graph(
        [
            PARSER + name
            for name in (
                "results-v1.json",
                "results-v2-before-compatibility-fix.json",
                "results.json",
                "manifest.json",
                "v1-to-v2.patch",
            )
        ],
        [
            "candidates.grammar.splits",
            "candidates.grammar.cases.H008",
            "candidates.grammar.cases.H013",
            "source_sha256",
        ],
        "18/20 original reserved became 20/20 regression; a separate new 20-case reserved split first scored 20/20.",
        [
            "Same agent authored labels and parser under approved policies; reserved does not mean blind external evaluation.",
            "Final v2 repeat uses already exposed data and is not another fresh holdout.",
            "The v1 runner source hash has no exact committed copy; source reconstruction verifies the parser only.",
        ],
        environment=env,
        unit="cases and percent",
        rows=improvement,
        failures=failures,
        raw_performance_by_run=raw_historical_performance,
        parser_reconstruction={
            "v1_reverse_patch_hash_verified": True,
            "v2_precompatibility_quantifier_reconstruction_hash_verified": True,
        },
        final_provenance=parser_provenance,
    )
    plots["5_hardware_timeline"] = graph(
        [STRATEGIES + f"hardware-{label}.json" for label in ("first", "repeat")],
        [
            "read_ms",
            "commands[].acceptance_roundtrip_ms",
            "commands[].client_completion_ms",
            "commands[].accepted_at",
            "commands[].started_at",
            "commands[].finished_at",
            "commands[].reported_on",
        ],
        "Both real-device trials completed OFF, ON, TOGGLE, TOGGLE and restored initial ON.",
        [
            "All server timestamps and server execution durations are null; do not infer start times, queue durations or a common wall-clock timeline.",
            "Plot each command relative to its own client submission; only the two toggles were submitted concurrently.",
            "Completion includes HTTP and 25 ms status polling; acceptance is a client round trip, not pure scheduler time.",
            "Two trials on one device do not establish reliability or independent-device hardware speedup.",
            "Two first-trial setup/recovery commands are disclosed in the report but absent from raw timing records.",
            "Backend commit, host details, raw wire-write/retry counts and device model were not recorded.",
        ],
        units={
            "durations": "ms",
            "timestamps_when_present": "server monotonic seconds",
            "state": "boolean",
        },
        trial_count=2,
        commands_per_trial=4,
        checks_per_trial=5,
        trials=hardware,
    )
    plots["6_scheduling_strategies"] = graph(
        [STRATEGIES + f"simulation-{p}.json.gz" for p in ("fast", "demo")],
        ["trials[]", "trials[].commands[]", "trials[].io_events[]", "source_sha256"],
        "Coalescing preserves final state in these trials but can omit every intermediate physical toggle.",
        [
            "Simulation through in-process ASGI; no socket/browser or real network timing.",
            "Fast profile: three repetitions per configuration/scenario; demo profile: one.",
            "Fast-profile source hashes do not all match a committed tree; the slower profile matches ce52439.",
            "Throughput is derived commands or writes divided by recorded convergence seconds, not a sustained-load benchmark.",
            "Raw per-request ASGI round-trip samples were not retained; per-trial distributions are available.",
            "A physical write to an unchanged value counts as an action but not a state transition.",
        ],
        units={
            "duration": "ms",
            "raw_timestamps": "monotonic seconds",
            "throughput": "commands/s or writes/s",
        },
        profiles=profiles,
        derived_formulae={
            "commands_per_second": "command_count * 1000 / confirmed_convergence_ms",
            "writes_per_second": "applied_writes * 1000 / confirmed_convergence_ms",
            "state_changes": "adjacent unequal booleans beginning with initial OFF",
            "individual_actions_preserved": "ordered applied-write targets exactly equal expected target per accepted action",
        },
        summaries=strategy_summary,
        trials=trial_rows,
        browser_checks={
            label: read(STRATEGIES + f"browser-{label}.json")
            for label in ("first", "final")
        },
    )
    plots["7_independent_devices"] = graph(
        [concurrency_path],
        [
            "benchmark",
            "accepted_commands",
            "physical_writes",
            "reference_agreement",
            "repetitions",
            "burst",
        ],
        "Two independent simulated 200 ms writes completed in a median 205.2379579981789 ms, versus serial 407.80920803081244 ms.",
        [
            "Nine samples per mode; confirmation reads are immediate.",
            "Original Bean already overlapped independent devices; this is comparison against a deliberately serial baseline.",
            "Stress results are a different workload, not a hardware throughput measurement.",
            "The 100000-command stress run was measured at 098511c, not the final parser or current checkout.",
        ],
        evaluated_source_commit=concurrency["commit"],
        provenance=provenance(concurrency, "098511c"),
        environment={k: concurrency[k] for k in ("platform", "python")},
        unit="ms",
        samples_per_mode=9,
        write_delay_ms=200,
        devices=2,
        benchmark=concurrency["benchmark"],
        stress={
            k: v
            for k, v in concurrency.items()
            if k not in ("benchmark", "source_sha256")
        },
        derived_stress_commands_per_second=concurrency["accepted_commands"]
        / concurrency["stress_seconds"],
    )
    plots["8_poll_race_timeline"] = graph(
        [verification_path, "tests/test_concurrency.py", "docs/concurrency-results.md"],
        [
            "historical[].poll_probe",
            "test_poll_batch_cannot_overwrite_completed_command",
        ],
        "After the delayed batch finished, baseline physical ON/cache OFF became physical ON/cache ON with shared ownership.",
        [
            "Event positions are ordinal, not measured time.",
            "The fixed run publishes A's poll under A's lock before the command; B's delay no longer holds A's publication.",
            "No diagnostic cause beyond the controlled test and inspected code is claimed.",
        ],
        units={"event_position": "ordinal", "power": "boolean"},
        new_verification_at=verification["checked_at_utc"],
        environment={k: verification[k] for k in ("python", "platform")},
        traces=[
            {"commit": r["commit"], "events": r["poll_probe"]}
            for r in verification["historical"]
        ],
        expected_final={"device_a_on": True, "cache_a_on": True},
    )
    plots["9_regression_before_after"] = graph(
        [
            verification_path,
            "docs/concurrency-baseline.md",
            "docs/concurrency-results.md",
        ],
        [
            "historical[].counts",
            "historical[].cases",
            "current_python.counts",
            "current_javascript",
        ],
        "The identical original 10-test file changes from 4 pass/6 fail to 10 pass/0 fail; the polling regression alone changes 0/1 to 1/1.",
        [
            "The full improvement includes room toggles, assistant confirmation, add observation and replacement-device fixes; it is not solely the poll fix.",
            "Current full-suite counts cover a larger suite and should not be plotted as the same denominator.",
        ],
        unit="tests",
        environment={
            k: verification[k] for k in ("python", "platform", "node_version")
        },
        historical=verification["historical"],
        current_commit=verification["checkout_commit"],
        current_python=verification["current_python"]["counts"],
        current_javascript=verification["current_javascript"],
    )
    for path in (
        "README.md",
        "docs/command-interpretation-decision.md",
        "docs/strategy-experiments.md",
        "app/static/js/app.js",
        "app/static/js/wake.js",
        "app/static/js/voice.js",
        "app/routers/wake.py",
        "tests/test_scheduler.py",
    ):
        source(path)
    return {
        "schema_version": 1,
        "kind": "Extraction of saved evidence; derived values labeled; null means unrecorded, never zero",
        "repository": REPOSITORY,
        "audited_checkout_commit": SNAPSHOT,
        "starting_commit": revision("bean-concurrency-baseline^{}"),
        "provenance_warning": "There is no single final commit to which all historical benchmark measurements apply. Source artifact commits are not automatically evaluated implementation commits.",
        "graphs": plots,
        "sources": SOURCES,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "evaluation/results/submission-evidence.json",
    )
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    data = build()
    if args.check:
        assert json.loads(args.output.read_text()) == data, (
            "Consolidated evidence is stale"
        )
        print(
            f"Verified {len(data['graphs'])} graph datasets against {len(SOURCES)} tracked sources"
        )
    else:
        args.output.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")
        print(f"Saved {len(data['graphs'])} graph datasets to {args.output}")


if __name__ == "__main__":
    main()
