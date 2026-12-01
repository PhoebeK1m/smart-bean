"""Recheck saved concurrency history without editing the active checkout.

Runs only simulated devices. The output records new checks separately from the
historical benchmarks; it does not replace or rerun those measurements.
"""

import argparse
import asyncio
import hashlib
import io
import json
import os
import platform
import re
import subprocess
import sys
import tarfile
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
TEST = "tests/test_concurrency.py"


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


async def probe():
    # Same event ordering as the frozen poll regression, with state observations
    # at the boundaries. Event numbers are ordinal, not elapsed milliseconds.
    from app.devices.manager import DeviceManager

    manager = DeviceManager(
        [{"id": id, "name": id, "type": "mock", "room": "Test"} for id in ("a", "b")]
    )
    await manager.refresh_all()
    events = []

    def record(event):
        events.append(
            {
                "ordinal": len(events),
                "event": event,
                "device_a_on": manager._devices["a"]._on,
                "cache_a_on": manager.get_state("a").on,
            }
        )

    record("initial")
    read_a, read_b = manager._devices["a"].get_state, manager._devices["b"].get_state
    captured, entered, release = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def capture_a():
        snapshot = await read_a()
        captured.set()
        return snapshot

    async def delay_b():
        snapshot = await read_b()
        entered.set()
        await release.wait()
        return snapshot

    manager._devices["a"].get_state = capture_a
    manager._devices["b"].get_state = delay_b
    async with asyncio.timeout(5):
        polling = asyncio.create_task(manager.refresh_all())
        try:
            await captured.wait()
            await entered.wait()
            record("A captured OFF; B held before poll completion")
            result = await manager.command("a", "on")
            assert result.on is True
            record("ON command returned confirmed ON")
        finally:
            release.set()
            await polling
        record("B released; poll completed")
    print(json.dumps(events))


def pytest_result(cwd, args, expected_failed, expected_total=None):
    with TemporaryDirectory(prefix="bean-pytest-report-") as directory:
        report = Path(directory) / "tests.xml"
        run = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                *args,
                "--tb=short",
                f"--junitxml={report}",
            ],
            cwd=cwd,
            env={**os.environ, "PYTHONPATH": str(cwd), "BEAN_TEST_TUYA_HARDWARE": "0"},
            capture_output=True,
            text=True,
            timeout=120,
        )
        if not report.exists():
            raise RuntimeError("Pytest did not create its result document")
        cases = ElementTree.parse(report).getroot().findall(".//testcase")
        rows = []
        for case in cases:
            status = "passed"
            for tag in ("failure", "error", "skipped"):
                if case.find(tag) is not None:
                    status = {
                        "failure": "failed",
                        "error": "error",
                        "skipped": "skipped",
                    }[tag]
            rows.append(
                {
                    "test": f"{case.attrib['classname']}::{case.attrib['name']}",
                    "status": status,
                }
            )
        counts = {
            status: sum(row["status"] == status for row in rows)
            for status in ("passed", "failed", "error", "skipped")
        }
        assert counts["failed"] == expected_failed and counts["error"] == 0, counts
        assert run.returncode == (1 if expected_failed else 0), run.returncode
        if expected_total is not None:
            assert len(rows) == expected_total
        return {"counts": counts, "cases": rows, "exit_code": run.returncode}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    frozen = git("show", f"f824d2b:{TEST}")
    assert frozen == git("show", f"e710e0a:{TEST}")
    output = {
        "checked_at_utc": datetime.now(UTC).isoformat(),
        "checkout_commit": git("rev-parse", "HEAD").decode().strip(),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "kind": "New verification of historical snapshots and current regressions; no hardware or benchmark rerun",
        "frozen_test_sha256": hashlib.sha256(frozen).hexdigest(),
        "historical": [],
    }
    for revision, failures in (("f824d2b", 6), ("e710e0a", 0)):
        commit = git("rev-parse", revision).decode().strip()
        with TemporaryDirectory(prefix="bean-history-") as directory:
            checkout = Path(directory)
            with tarfile.open(fileobj=io.BytesIO(git("archive", commit))) as archive:
                archive.extractall(checkout, filter="data")
            assert (checkout / TEST).read_bytes() == frozen
            result = pytest_result(checkout, [TEST], failures, 10)
            observed = subprocess.check_output(
                [sys.executable, str(Path(__file__).resolve()), "--probe"],
                cwd=checkout,
                env={**os.environ, "PYTHONPATH": str(checkout)},
                timeout=15,
            )
            events = json.loads(observed)
            assert events[-1]["device_a_on"] is True
            assert events[-1]["cache_a_on"] is (failures == 0)
            output["historical"].append(
                {"commit": commit, **result, "poll_probe": events}
            )
        print(f"{revision}: {result['counts']}", flush=True)
    output["current_python"] = pytest_result(ROOT, ["-m", "not network"], 0)
    node = subprocess.run(
        ["node", "--test", *map(str, sorted((ROOT / "tests").glob("*.cjs")))],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert node.returncode == 0, "JavaScript regression failure"
    output["current_javascript"] = {
        key: int(re.search(rf"^# {key} (\d+)$", node.stdout, re.M)[1])
        for key in ("tests", "pass", "fail", "skipped")
    }
    output["node_version"] = subprocess.check_output(
        ["node", "--version"], text=True
    ).strip()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(output, indent=2) + "\n")
    print("Current Python:", output["current_python"]["counts"])
    print("Current JavaScript:", output["current_javascript"])


if __name__ == "__main__":
    if sys.argv[1:] == ["--probe"]:
        asyncio.run(probe())
    else:
        main()
