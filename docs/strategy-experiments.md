# Toggle consistency experiments

Recommendation: use **fresh reads and confirmation** for ordinary personal-home
toggles. Keep coalescing as an optional final-state operation for deliberate
bursts, and choose a window from measured arrival patterns. Desired-state toggles
save a read but introduce a different meaning of TOGGLE and more recovery policy.
The measurements below do not justify making that the default for this home.

The [repository evidence bundle](../evaluation/results/strategy-experiments/README.md)
contains both actual-plug trials, browser checks, all 231 simulated trial summaries
and compressed full simulation traces. The measurements below link to that saved
evidence; temporary files are not required to inspect the results.

These are configurable experiments, not a production migration. `app.main`, the
device adapters and `DeviceManager` keep their existing execution behavior. The
experiment's baseline calls that existing manager; it is distinct from the older
`bean-concurrency-baseline` project tag. All new strategy routes are mounted only
by `evaluation.demo`, against a separate simulated household.

## Run and compare

```sh
uv sync --locked
uv run uvicorn evaluation.demo:app --host 127.0.0.1 --port 8012
```

Open http://127.0.0.1:8012/experiments.html?client=A, then **Open Window B**.
The ordinary `/live.html` now links to this view. Select a strategy and press
**Start / reset experiment**. The two windows share the selected strategy,
devices and backend receipts. Reset requires all commands and observations to
settle; it sets the fixture OFF and clears its measurements.

Send ON/OFF/TOGGLE, a concurrent burst of 1/2/3/10/100 toggles, or a mixed burst.
Every burst launches its HTTP requests without awaiting earlier receipts. The
history shows actual server order, not assumed click or input order. Independent
targets can execute concurrently; commands whose target sets intersect retain
acceptance order. A room reserves all of its members, including when an
individual command overlaps that room.

Each device shows simulated physical truth, last-reported state, desired state,
I/O counts and unresolved intent. Expand **Latency and faults** to change read,
write and confirmation delays, availability, or inject a failed write, lost
acknowledgement or stale read. External ON/OFF deliberately bypasses the cache.
Use **Read all devices now** to make an explicit observation. Initialization
reads are excluded from counts; background polling is disabled in this experiment
so it cannot silently change a stale-cache scenario or add unaccounted reads.

Use **Keep comparison row** before resetting to retain measured summaries in
that window. **Save results JSON** exports its full snapshot. Compare identical
commands, initial states and delays. Rows are not a claim that unlike workloads
are equivalent; detailed fault outcomes remain in command results.

Three presentation scenes:

1. Starting OFF, send two Desk toggles in fresh mode. Repeat in coalescing mode
   with a 100 ms window. Both finish OFF; fresh physically writes twice, while a
   single coalesced batch writes zero times and still verifies OFF.
2. Reset, externally switch Desk ON, then TOGGLE without observing first. Fresh
   turns it OFF. Desired mode changes its still-OFF intent to ON and leaves the
   physical device ON. Repeat with a room to expose the existing baseline's
   cached room decision.
3. Give Desk a 2,000 ms write delay. A sends Bedroom ON; while it is running, B
   sends Desk OFF and Porch ON. Porch finishes first. Desk OFF waits for the room
   operation. This demonstrates overlapping accepted requests and independent
   execution without claiming conflicting writes should overlap.

## Contracts and failure policies

| Strategy | Toggle input | Physical operations | External changes and failures |
| --- | --- | --- | --- |
| Existing baseline | Fresh read for individual toggle; protected cache for room toggle | Each command writes and confirms | Retains existing partial-failure behavior; offline room members do not determine the room target |
| Fresh | Read every target immediately before calculating each toggle, while holding its reservation | One write and confirmation per successful device command; explicit ON/OFF needs no initial read | Unknown member prevents calculating a room toggle. A later toggle reads again. Failed or unconfirmed work stays visible; no automatic toggle replay |
| Desired | Apply accepted commands synchronously to desired state | Each logical target is written and confirmed asynchronously in acceptance order | Idle observations adopt external changes only when there is no active or unresolved intent. Failed intent is retained. Explicit reconciliation submits current ON/OFF intent; it never replays TOGGLE |
| Coalesce | Fresh initial observation for each frozen batch, then logical transitions in acceptance order | Write only changed final targets, then confirm every target, including no-ops | Unknown initial state fails the batch before dispatch. Verification failure fails the batch. Arrivals after freezing join a later batch; dispatched operations are never canceled |

Desired and reported state are separate. A confirmation of an older accepted
command updates reported state without overwriting newer desired intent. Device
observations and publication use the same device locks, so a delayed observation
cannot publish over a later completed Bean write. An observation arriving while
intent is pending does not adopt that state as new intent. A failed write leaves
intent unresolved even if a subsequent observation happens to match it; explicit
reconciliation confirms it through a new ON/OFF operation. This conservative
experiment has no hidden periodic or automatic retry loop.

A room TOGGLE means all OFF when every member is ON, otherwise all ON. It does
not invert each member separately. Fresh mode's unknown-member policy is
intentionally stricter than the baseline's. Group writes remain non-atomic:
partial physical success is possible and is exposed in per-device outcomes.

Pending requests with connected, overlapping target sets form coalescing batches;
disjoint sets proceed independently. Window 0 collects only requests pending
when dispatch runs. Windows 25/50/100 ms wait from the oldest request's acceptance,
so an endless stream cannot keep restarting a batch's timer. Batches freeze
before their first read. This deliberately conservative boundary gives in-flight
work a clear owner and prevents newer work from changing an already-dispatched
batch. Connected room groups can cause extra waiting within that conflict set.

All members of a successful multi-command batch are labeled **coalesced**, and
their outcome is explicitly the **batch final state**. Their completion time is
when that final state is verified, not when each intermediate logical transition
was physically executed. For example, OFF → TOGGLE → TOGGLE → OFF can complete
without the light ever turning ON. This is a final-state contract, not identical
physical behavior with better performance.

## What confirmation can establish

Fresh reads fix the stale-cache decision, but cannot guarantee a permanently
accurate physical state. A wall switch or vendor app can change the device after
the read, during transport, or after confirmation. Bean's locks order Bean's
commands; they cannot lock a physical switch. These adapters provide no atomic
compare-and-set against an observed device version.

The simulator captures a read at its start and returns it after its delay. Tests
deliberately change physical state during confirmation: every strategy can
successfully confirm a sample that has become stale by completion. A mismatching
confirmation is a failure, but a stale observation that happens to equal the
target is not detectable from an unversioned boolean response. UI physical truth
is a simulator oracle, never an input that the controller can secretly inspect.

Thus “verified convergence” means matching the last received observations, not a
promise that no later external change occurred. The live metric starts with the
first accepted request after reset and includes gaps between later requests.
Reset between timed workloads. Failed/unresolved work has no convergence time.

## Measured comparison

Measured November 30, 2026, on macOS ARM64 / Python 3.12.4. The main comparison
ran 210 trials: seven configurations × ten scenarios × three repetitions. Nine
manually specified sequences live in `tests/fixtures/strategy_scenarios.json`;
the tenth sends ten toggles spaced 10 ms apart. All trials reached their specified
final state. The fixture includes single, 2/3/10/100 toggles and mixed ON/OFF/TOGGLE
sequences. Correctness under faults is covered separately below.

**Synthetic profile: 5 ms reads, 10 ms writes, 5 ms confirmations.** These are
configured simulator delays, not measured Tuya delays. Medians of three trials:

| Strategy / window | Single toggle convergence | 100-toggle convergence | Reads / writes for 100 toggles |
| --- | ---: | ---: | ---: |
| Baseline | 23.3 ms | 2,574.7 ms | 200 / 100 |
| Fresh | 23.4 ms | 2,640.5 ms | 200 / 100 |
| Desired | 17.4 ms | 1,857.0 ms | 100 / 100 |
| Coalesce 0 ms | 22.3 ms | 40.2 ms | 2 / 0 |
| Coalesce 25 ms | 48.5 ms | 41.4 ms | 2 / 0 |
| Coalesce 50 ms | 73.9 ms | 64.9 ms | 2 / 0 |
| Coalesce 100 ms | 124.1 ms | 115.6 ms | 2 / 0 |

The initial refresh and final confirmation account for the coalesced pair of
reads even when no write is needed. Desired mode removes one read per toggle;
it still sends every physical command. Its lower latency buys different semantics
after an unobserved external change or a failed earlier command.

With ten toggles arriving 10 ms apart, the same fast synthetic device produced:

| Coalescing window | Median convergence | Reads across three trials | Applied writes in each trial |
| --- | ---: | --- | ---: |
| 0 ms | 118.2 ms | 14, 12, 12 | 4 |
| 25 ms | 138.2 ms | 8, 8, 8 | 4 |
| 50 ms | 122.2 ms | 4, 4, 4 | 0 |
| 100 ms | 115.7 ms | 2, 2, 2 | 0 |

The 25 ms window reduced reads but increased delay without reducing writes in
this workload. The 100 ms window collected the entire short burst, while adding
roughly 100 ms to an isolated toggle. Window choice depends on arrivals, device
latency and tolerance for skipped intermediate states; 25 ms is not an automatic
best choice. Exact batch boundaries can vary with event-loop scheduling.

A second, **synthetic demo profile of 50/200/50 ms**, ran 21 trials, one per
configuration/scenario for single, 100 simultaneous and ten spaced toggles. Fresh
took 306.6 ms for one toggle and 30.64 seconds for 100; desired took 254.2 ms and
25.54 seconds. Coalescing 0 ms took 304.4 ms for one and 144.9 ms for 100; the
100 ms window took 406.5 ms and 206.7 ms. The coalesced 100-toggle runs used zero
writes. These are individual observations, not robust latency percentiles.

Timing includes queueing, Python work, verification and timer scheduling, so it
exceeds configured sleep totals. The comparison drives real FastAPI handlers
through in-process ASGI HTTP; it excludes socket/browser transport. It records
handler acceptance time, ASGI request round trips, per-command completion
median/p95/max, convergence, counts, command traces and physical I/O events.
In the fast 100-toggle trials, median per-trial ASGI acceptance p95 was below
1 ms for every strategy. This does not imply sub-millisecond browser networking.

The installed-Chrome, two-context test supplies a separate real-HTTP check. Two
toggles completed in 609.5 ms baseline, 615.6 ms fresh, 505.2 ms desired and
201.5 ms coalesced with a 100 ms window, using respectively 2/2/2/0 writes.
It verified that second requests were accepted before earlier operations finished,
room/device conflicts stayed ordered, independent Porch finished first, both
windows agreed, and reset during a command was rejected. No JavaScript errors.

## Actual device observations

These initial baseline-only observations are followed by a
[matched ordered/coalesced Tuya experiment](tuya-strategy-experiment.md),
with repeated 2/3/4/5-toggle hardware and simulation workloads.

With permission, the existing local Bean backend controlled the supplied Tuya
`light`. Starting ON, it executed OFF, ON, then two concurrently submitted
TOGGLE requests, and verified the original ON state afterward.

| Actual baseline API observation | Measured value |
| --- | --- |
| Five physical-check request round trips | 198.3, 59.9, 61.6, 40.5, 57.9 ms; median 59.9 ms |
| OFF / ON receipt round trips | 2.26 / 2.54 ms |
| OFF / ON completion observed by client | 359.9 / 311.8 ms |
| Concurrent toggle receipt round trips | 1.95 / 3.23 ms |
| First / second toggle completion observed by client | 2,161.2 / 2,705.5 ms |
| Final reported power | ON, matching the starting state |

The running hardware backend predates per-command timing fields, so these
completion numbers include HTTP and status polling at 25 ms intervals. Its
background polling and lock waiting are also present. They cannot separate
physical write time, confirmation time, retries or transport variability; no
experimental-strategy hardware speedup is claimed. We measured the baseline on
hardware and all strategies in simulation. There is only one controlled device,
so independent-device hardware concurrency was not measured.

An initial probe encountered the older response schema after issuing OFF; ON was
explicitly restored before the successful trial. Those two setup/recovery commands
are excluded from the table. The harness now supports the older schema and has
mock-transport tests for restoration after a status-observation failure. The
[first hardware result](../evaluation/results/strategy-experiments/hardware-first.json)
is saved in the repository without local keys or the device's network address.

The requested repeat also succeeded, starting and finishing ON. Its actual
[saved result](../evaluation/results/strategy-experiments/hardware-repeat.json)
contains the following measurements:

| Command (server sequence) | Receipt round trip | Client-observed completion | Reported power |
| --- | ---: | ---: | --- |
| OFF (#13) | 2.4 ms | 332.4 ms | OFF |
| ON (#14) | 1.2 ms | 308.7 ms | ON |
| First concurrent TOGGLE (#15) | 2.1 ms | 370.6 ms | OFF |
| Second concurrent TOGGLE (#16) | 3.4 ms | 761.4 ms | ON |

Five physical-check request round trips were 101.9, 50.3, 36.6, 48.3 and 51.8 ms.
Both toggles were launched together; the server assigned their order. All four
commands completed and `restored` was true. The repeat's lower toggle completion
times demonstrate variability, not a software speedup: no execution-strategy
change was made between these hardware trials.

The real measurements establish that acceptance remains quick while execution
can be much slower and variable. They do not identify the cause of the slow first
toggle, and are too small a sample to estimate reliability or tail latency.

## Correctness checks and reproduction

The 137 strategy tests exercise all seven configurations against the shared
manual fixtures, requests during in-flight writes, external changes without cache
updates, unavailable members, failed writes, lost acknowledgements, delayed/stale
confirmation, overlapping rooms/devices, and independent concurrency. Gated I/O
proves another HTTP request can be accepted while physical work remains blocked.
Additional checks cover atomic settings validation, reset during an observation,
desired-state reconciliation, and the external-change limitation above.

```sh
uv run pytest -q tests/test_strategies.py tests/test_hardware_measurement.py
BEAN_TEST_TUYA_HARDWARE=0 uv run pytest -q -m 'not network'
node --test tests/*.cjs
uv run python -m evaluation.compare_strategies \
  --output /tmp/bean-strategy-comparison.json
uv run python -m evaluation.compare_strategies \
  --read-ms 50 --write-ms 200 --confirm-ms 50 --repetitions 1 \
  --scenario single_toggle --scenario hundred_toggles \
  --scenario ten_toggles_spaced_10ms --output /tmp/bean-strategy-demo-profile.json
uv run --no-project --with playwright==1.65.2 python scripts/check_strategy_demo.py \
  --url http://127.0.0.1:8012 \
  --browser '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' \
  --output /tmp/bean-strategy-browser.json
```

Before the final two harness tests were added, the full offline suite passed
465 tests (one hardware test skipped, two network tests deselected); the two
harness tests also passed. The JavaScript suite passed 60 tests. The new Python
files pass Ruff checks and formatting. Measurements record source SHA-256 hashes,
profile, platform, repetitions and individual samples. Selected measurement
evidence is saved under `evaluation/results/strategy-experiments/`: readable
per-trial summaries plus losslessly compressed full simulation records. Hardware
and browser records are small, readable JSON files. The bundle includes checksums;
future scratch runs can continue writing to `/tmp`.

Hardware measurements are optional and use the normal backend's encrypted-key
setup. The harness needs no key of its own. Default use is read-only:

```sh
uv run python -m evaluation.measure_hardware --device light \
  --url http://127.0.0.1:8000 --output /tmp/bean-hardware-reads.json
# Only when switching that device is authorized:
uv run python -m evaluation.measure_hardware --device light --allow-switch \
  --url http://127.0.0.1:8000 --output /tmp/bean-hardware-switching.json
```

## Decision

Fresh mode has one understandable ownership rule: reserve the targets, observe,
decide, write, confirm, then release. Its added cost is a physical read per toggle,
while HTTP acceptance and other devices stay responsive. The experiment's strict
unknown-room policy avoids guessing from only some members. This is the strongest
fit for the stated preference for predictable behavior and modest delay.

Desired mode adds state initialization, intent ordering, failure retention,
adoption rules and reconciliation. It helps responsiveness of *logical intent*,
but command acceptance was already asynchronous. The measured saved read does
not resolve the surprise of toggling an unobserved external change or interpreting
a new toggle after a failed earlier command.

Coalescing offers the largest reduction in device/network operations, at the cost
of batching machinery, group bookkeeping, an initial-read dependency even for
explicit commands, and a different completion contract. Keep it available for
explicitly final-state workloads. Start with immediate pending coalescing; add
50 or 100 ms only if measurements of the intended burst pattern justify the
single-command delay. Do not silently coalesce ordinary physical toggles until
that behavior is an accepted product choice. Production remains unchanged while
these tradeoffs are evaluated.
