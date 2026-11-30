# Evaluation evidence — 2026-11-30

Evaluated implementation: `098511c6b2f0cb97fa903380f605080899974a4c`.
Machine: macOS 15.6.1 ARM64, Python 3.12.4, uv 0.12.3, Node 22.17.1.
Later documentation commits do not change the measured implementation. Source
SHA-256 values and every timing sample are preserved in
[`concurrency.json`](../evaluation/results/concurrency.json).

## Acceptance results

| Approved criterion | Observed result | Evidence / boundary |
| --- | --- | --- |
| Exact independent reference agreement | 100% | All final physical/cache states, per-command outcomes and per-device write sequences |
| Deterministic regressions pass | 10/10 backend concurrency tests; browser regressions pass | Events and deferred responses force interleavings |
| 1,000 repetitions of 100 submissions | 100,000 accepted commands | Seeds 20261130 through 20262129; eight devices in four rooms |
| No missing / duplicated accepted execution | 0 missing commands, 0 extra writes | 266,865 physical writes exactly match the reference |
| No deadlocks in evaluated workloads | 0 | Every burst finished within its 30-second guard |
| No stale overwrite in deterministic tests | 0 | Poll publication, initial add observation, HTTP response ordering |
| Independent-device median <=300 ms | 205.238 ms | Nine two-device measurements, each power write delayed 200 ms |
| Serial performance baseline | 407.809 ms median | Same manager and operations, submitted and awaited one at a time |
| Existing regression coverage | 303 Python passed, 1 hardware test skipped; 46 JavaScript passed | Two live weather tests passed; real hardware/voice not established |
| Dashboard demo | Two pages passed; no JavaScript errors | Headless Chrome 158.0.8127.88, 800×480, isolated simulated backend |

The stress run took 48.986 seconds. It mixed ON/OFF/toggle with individual,
room, and overlapping explicit groups, plus concurrent polling. Seeded read/write
delays ranged up to 0.0002 seconds. This is a scheduling/correctness workload;
real-network latency is not simulated by that tiny delay. Independent manual
fixtures check the reference itself, including mixed room states.

Serial timing samples ranged 404.080–412.451 ms; concurrent samples ranged
202.236–206.706 ms. Confirmation reads are immediate for this benchmark. Time
includes scheduler overhead and confirmation. This establishes useful retained
parallelism against a serial baseline, not a speedup over the original Bean,
which already overlapped independent device operations. There is no claim of a
physical-light latency guarantee or general proof from finite random testing.

## Reproduction

```sh
uv sync --locked
BEAN_TEST_TUYA_HARDWARE=0 uv run --no-sync pytest -q
node --test tests/*.cjs
uv run python -m evaluation.run --repetitions 1000 --burst 100 \
  --seed 20261130 --max-delay 0.0002 --benchmark 9 \
  --output /tmp/bean-concurrency-results.json
```

The recorded full Python run reported 303 passed, 1 skipped in 2.81 seconds.
For an offline run, add `-m 'not network'`; this deselects the two live weather
tests. Hardware remains explicitly disabled above. Ruff 0.17.6 formatting and
the correctness/import checks `--select E4,E7,E9,F,I` passed on changed Python
files; this is not a claim that all optional Ruff rules pass the whole repository.

[`test_concurrency.py`](../tests/test_concurrency.py) covers the starting bugs and
individual toggle parity controls. [`test_scheduler.py`](../tests/test_scheduler.py)
covers acceptance, overlapping reservations, capacity, partial failures, unknown
outcomes, cancellation chains, draining, timeout recovery, disconnects, shutdown,
and API behavior. [`test_reference.py`](../tests/test_reference.py) supplies manual
expectations and four seeded integration comparisons. The stress runner checks
the same independent semantics at larger scale.

For the browser check, first start the isolated backend from the
[demo guide](concurrency-demo.md), then run:

```sh
uv run --no-project --with playwright==1.65.2 python \
  scripts/check_concurrency_demo.py \
  --browser '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' \
  --output /tmp/bean-browser-demo.json
```

Use the path to an installed Chrome/Chromium on your machine, or omit `--browser`
if Playwright's browser is already installed. The script checks the backend's
demo title before issuing actions, uses an isolated browser profile, clicks
independent room controls on separate pages, submits ordered ON/OFF commands,
and verifies two concurrent room toggles and both pages' final state. The actual
report is [`browser-demo.json`](../evaluation/results/browser-demo.json).
This automated exercise is not a human presentation rehearsal.

## Real debugging story: a poll batch overwrote a confirmed command

1. At `875bc98`, `DeviceManager.refresh_all` gathered all device reads and only
   then published their states. Unlike `refresh_device`, it did not own each
   device lock through publication.
2. The regression let device A report OFF, then held device B's poll behind an
   Event. A command successfully set A ON and published ON while B was held.
3. Releasing B allowed the old poll batch to publish A=OFF. The independent
   expected cache state was ON. This failed before the fix, without timing sleeps.
4. Commit `f824d2b` recorded the failing tests before production changes. Its
   Python run had six failures and four passing controls; the browser stale-poll
   test also failed. Passing individual toggle/overlap controls distinguish
   inherited correctness from new contributions.
5. Commit `e710e0a` made each polling read and publication share per-device
   ownership with the complete command and confirming read. It also centralized
   group acceptance, fixed protected room decisions, rejected old device
   incarnations, and added browser response version checks.
6. The original expected results were retained. All ten backend cases and the
   browser cases pass with the fix. Run `uv run python
   scripts/reproduce_concurrency_baseline.py` to recreate the six original
   failures in a disposable archive without switching the active checkout.

## Remaining validation

No known regressions were found in these automated checks. They do not establish
physical Tuya behavior, real microphone/session reliability, Dell timing, restart
durability, multi-process coordination, or correctness against other controllers.
Group failure has explicit partial outcomes, not rollback. Cancellation drains
native work and can exceed its nominal deadline. A full secret-content/history
audit and legacy OAuth storage migration remain before any publication. No push
or deployment was performed.
