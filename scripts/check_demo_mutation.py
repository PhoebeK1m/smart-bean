"""Prove the labeled checks catch a broken exception rule in a disposable copy."""

import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]


def main():
    with TemporaryDirectory(prefix="bean-mutation-") as directory:
        checkout = Path(directory)
        # Copy current Python sources, not .env, credentials, device config, or Git.
        for package in ("app", "evaluation"):
            for source in (ROOT / package).rglob("*.py"):
                target = checkout / source.relative_to(ROOT)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)
        tests = checkout / "tests"
        (tests / "fixtures").mkdir(parents=True)
        for relative in ("test_live_demo.py", "fixtures/assistant_demo_commands.json"):
            shutil.copyfile(ROOT / "tests" / relative, tests / relative)
        shutil.copyfile(ROOT / "pyproject.toml", checkout / "pyproject.toml")
        service = checkout / "app/assistant/service.py"
        source = service.read_text()
        predicate = "device.id != excluded.id"
        if source.count(predicate) != 1:
            raise SystemExit(
                "Exception implementation changed; update the deliberate mutation."
            )
        # Deliberate defect: include the excluded device in the OFF target set.
        service.write_text(source.replace(predicate, "True"))
        report = checkout / "mutation.xml"
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "tests/test_live_demo.py",
                "-k",
                "labeled_commands",
                "--tb=short",
                f"--junitxml={report}",
            ],
            cwd=checkout,
            env={
                **os.environ,
                "PYTHONPATH": str(checkout),
                "BEAN_TEST_TUYA_HARDWARE": "0",
            },
        )
        if not report.exists():
            raise SystemExit("Mutation check did not produce test results")
        suites = ElementTree.parse(report).getroot().findall("testsuite")
        counts = {
            key: sum(int(suite.attrib[key]) for suite in suites)
            for key in ("tests", "failures", "errors")
        }
        if result.returncode != 1 or counts != {"tests": 8, "failures": 2, "errors": 0}:
            raise SystemExit(
                f"Unexpected mutation result: {counts}, exit={result.returncode}"
            )
        print(
            "Detected the deliberate defect: two labeled cases failed; six controls passed. Working tree unchanged."
        )


if __name__ == "__main__":
    main()
