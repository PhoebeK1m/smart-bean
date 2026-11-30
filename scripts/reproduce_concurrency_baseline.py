"""Reproduce recorded failures in a temporary checkout without changing HEAD."""

import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]


def main():
    with TemporaryDirectory(prefix="bean-baseline-") as directory:
        checkout = Path(directory)
        archive = checkout / "baseline.tar"
        subprocess.run(
            [
                "git",
                "archive",
                "--format=tar",
                "--output",
                str(archive),
                "bean-concurrency-baseline",
            ],
            cwd=ROOT,
            check=True,
        )
        subprocess.run(["tar", "-xf", str(archive), "-C", str(checkout)], check=True)
        source = subprocess.check_output(
            ["git", "show", "f824d2b:tests/test_concurrency.py"], cwd=ROOT
        )
        (checkout / "tests" / "test_concurrency.py").write_bytes(source)
        report = checkout / "baseline-results.xml"
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "tests/test_concurrency.py",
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
            raise SystemExit("Baseline test execution did not produce a report")
        suites = ElementTree.parse(report).getroot().findall("testsuite")
        counts = {
            key: sum(int(suite.attrib[key]) for suite in suites)
            for key in ("tests", "failures", "errors")
        }
        if result.returncode != 1 or counts != {
            "tests": 10,
            "failures": 6,
            "errors": 0,
        }:
            raise SystemExit(
                f"Unexpected baseline result: {counts}, exit={result.returncode}"
            )
        print(
            "Reproduced the recorded baseline: 6 failed assertions, 4 passing controls."
        )


if __name__ == "__main__":
    main()
