# Reproducible final demonstration

For a shorter dashboard-and-voice presentation, follow the
[five-minute workflow](presentation-demo.md) using `config/devices.demo.json`.

Run from the repository root. Install dependencies with `uv sync --locked`.
Use one backend worker. No paid APIs, LLM, credentials, microphone, or physical
devices are required for this demonstration.

For selectable fresh-read, desired-state and coalescing experiments, follow
[the strategy comparison and measured findings](strategy-experiments.md).
The live page links to `/experiments.html`; that view uses a separate simulated
household and shares its own state across two windows.

## Main demonstration: two independent windows

Start `uv run uvicorn evaluation.demo:app --host 127.0.0.1 --port 8001`.
Open http://127.0.0.1:8001/live.html?client=A and use **Open Window B**. Arrange
them side by side; both must use port 8001 on the same backend. The page has room
and individual controls, a typed assistant, simulation settings, and a shared
command history. No scripted sequence runs automatically. Reset before beginning.

Allow roughly ten minutes for these interactions, five for the correctness checks
and decisions, and five for questions. State the expected outcome before acting.

| Scene | Actions | Independently expected result |
| --- | --- | --- |
| Same-room conflicts | Choose Bedroom and ON + TOGGLE or ON + OFF; click **Submit both requests** | Both requests launch before waiting for either receipt. ON accepted first means final OFF; ON accepted second means final ON. The second operation waits for the first to finish. |
| Ordinary workflow | A types `Turn on bedroom lights` | Desk and Bedside ON, Porch OFF; both windows agree |
| Independent devices | Set Desk delay to 3 seconds. A sends Desk ON, then B sends Porch ON while Desk is running | Porch finishes before Desk; inspect backend start/end timestamps |
| Conflicting targets | A sends Bedroom ON, then B sends Desk OFF while the group is pending | When group acceptance precedes individual acceptance: Desk OFF, Bedside ON |
| Original room bug | Reset, set Desk delay to 3 seconds, toggle Bedroom once from each window | Starting uniformly OFF, two room toggles finish with Desk and Bedside OFF |
| Partial failure | Set Bedside offline, send Bedroom ON | Desk ON; Bedside offline with a failed member result, not a claim that the whole room succeeded |
| Inspect failure | Type `Which devices are offline?` | Bedside is listed; no new power command |
| Exception | Reset, turn on all devices, then type `Turn off everything except Porch` | Desk and Bedside OFF, Porch stays ON |
| Unsupported target | Type `Turn off everything except Missing` | Clarification; no new command and no state change |

Let the audience choose another target or reverse the order. The history reports
the actual server acceptance order; mouse-click timing alone is not the ordering
contract. The room controls and typed room toggle use the original failing room
operation. The older macro's explicit device-list toggles are a different operation.

The paired-request control sends both ordinary HTTP requests from the current
window with `Promise.allSettled`; it does not wait for the first receipt or force
an acceptance order. Exact simultaneous arrival is not a server ordering rule.
The live browser check verifies that both were accepted before the first finished,
that execution intervals for this same-room pair do not overlap, and that both
windows show the state dictated by acceptance order. Controlled backend tests
exercise both orders for ON/OFF and ON/TOGGLE. Other commands or failed devices can
change the expected outcome; the history retains the actual results.

Reset sets all current simulated devices OFF, online, and back to 200 ms write
delays. It preserves command history. Reset rejects outstanding commands, and
device settings reject pending work on that device. Wait for completion before
changing the fixture; this prevents reset from racing accepted writes. Offline
devices retain their simulated physical power state but report unknown power and
ignore writes until reconnected. Only the simulator exposes these settings.

Both visible windows refresh once per second. History contains recent records and all active
commands; timestamps use the backend's monotonic clock. Execution time includes
lock waiting and confirmation. Window A/B are presentation labels, not accounts.
The normal dashboard remains available and also refreshes once per second on the
demo backend; its production refresh remains five seconds. Hidden tabs stop
polling. Add `--no-access-log` to the server command to hide routine HTTP logs.

Run the two-browser check using installed Chrome/Chromium:

```sh
uv run --no-project --with playwright==1.65.2 python scripts/check_live_demo.py \
  --browser '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' \
  --output /tmp/bean-live-browser.json
```

This drives live controls in two independent browser contexts and observes the
ordinary dashboard in a third. It checks the table's outcomes, shared history,
dashboard device cards, independent execution, and conflicting-command timing.
It checks the backend's title before issuing commands. The observed Chrome run
passed with no JavaScript errors. Desk's 1-second write overlapped Porch's 200 ms
write, and Porch finished first; these are simulator observations, not hardware
latency claims. A human presentation rehearsal is still needed.

The eight labeled cases in `tests/fixtures/assistant_demo_commands.json` specify
initial power, offline members, exact final power, written device IDs, and query
results. They were written before the command implementation. Check them with:

```sh
uv run pytest -q tests/test_live_demo.py
uv run python scripts/check_demo_mutation.py
```

The mutation command copies current Python sources into a temporary directory,
deliberately removes the exception filter, and requires exactly two failed cases
and six passing controls. One case catches an excluded ON device being turned OFF;
the other catches a forbidden write even when the excluded device was already OFF.
The active checkout is never modified. This is deliberate fault injection, separate
from the real debugging story and baseline reproduction below.

## Repeatable macro and deeper evidence

For a one-click version, start the backend above and open
http://127.0.0.1:8001/demo.html. Select two simulated devices, optionally include
the ten-toggle burst, and press **Run concurrency demo**. It presents the serial
and concurrent cases, an overlapping group/individual conflict, and two explicit
group toggles with checked outcomes. It restores the selected devices' original
power states. **Save results** exports the observed timings and command records.
This macro targets only its two selected IDs; the room-specific test below remains
a separate demonstration of room-wide toggle semantics.

**Stop & restore** requests cancellation and waits before attempting restoration.
Keep the page open until cleanup completes. Missing receipts or unsuccessful
restoration are shown as failures. Browser timings include HTTP and status polling
and should not be substituted for the controlled benchmark's acceptance result.

1. Start `uv run uvicorn evaluation.demo:app --host 127.0.0.1 --port 8001`.
   Open http://127.0.0.1:8001 in two browser windows and navigate to Lights.
   The initial devices are Desk and Bedside in Bedroom, plus Porch in Outside.
   Each simulated power write takes 200 ms. Configuration edits stay in a
   temporary directory. Physical-device creation is rejected.
2. Tap independent room/device controls in both windows. Then send conflicting
   commands to one device. Explain that order starts at backend acceptance.
3. Open http://127.0.0.1:8001/docs. Submit two room toggles through
   `POST /api/commands`, observe their IDs and increasing sequence numbers, and
   inspect completion with `GET /api/commands/{id}`. Start uniformly OFF: two
   toggles return the room to OFF. A mixed room follows the documented all-on rule.
4. Run the deterministic concurrency suite:
   `uv run pytest -q tests/test_concurrency.py tests/test_scheduler.py`.
   Show `test_poll_batch_cannot_overwrite_completed_command` and its controlled
   slow-peer event. Compare with the recorded red-test commit `f824d2b` and the
   baseline reproduction script below.
5. Run the sequential comparison:
   `uv run pytest -q tests/test_reference.py`. Explain that the reference has no
   production imports and checks exact state and per-device write sequences.
6. Display `evaluation/results/concurrency.json`. To reproduce all measurements:

   ```sh
   uv run python -m evaluation.run --repetitions 1000 --burst 100 \
     --seed 20261130 --max-delay 0.0002 --benchmark 9 \
     --output /tmp/bean-concurrency-results.json
   ```

   For a short live run, use `--repetitions 1 --benchmark 5`. The full run is
   evidence, while the short run keeps presentation timing predictable.
7. Explain one limitation: cancellation can stop waiting but cannot undo a
   physical write. The scheduler drains work, records uncertainty, and never
   repeats a logical toggle automatically.

Reproduce the starting bug without switching or modifying the active checkout:

```sh
uv run python scripts/reproduce_concurrency_baseline.py
```

This creates a temporary archive of the approved tag, injects the already-recorded
regression tests from `f824d2b`, and expects six failing assertions and four passing
controls. It runs no real hardware or weather tests and deletes its temporary
checkout afterward. No Git history is rewritten and no remote is contacted.

Offline regression command:

```sh
BEAN_TEST_TUYA_HARDWARE=0 uv run pytest -q -m 'not network'
node --test tests/*.cjs
```

The ordinary full Python suite additionally runs two live weather tests. The
opt-in physical Tuya recovery test remains skipped unless explicitly enabled.

The automated two-page browser check and its measured result are documented in
[the evaluation report](concurrency-results.md). It validates the simulated
dashboard through an installed Chromium browser without needing a real account.

The six-slide PDF is [final-writeup.pdf](final-writeup.pdf). Regenerate it from
the recorded results and editable Python source with:

```sh
uv run --no-project --with reportlab==5.1.2 python scripts/build_final_slides.py
```

This optional documentation tool is separate from Bean's runtime dependencies.
The deck identifies the final evaluated implementation commit; documentation and
artifact commits may follow it. Record `git rev-parse HEAD` when submitting the
repository. No remote update is part of this workflow.

For a separate physical-light demonstration, use the normal `app.main:app`
startup and existing encrypted-key instructions in README. Do not run competing
backend workers or the direct plug-control maintenance script at the same time.
Physical control, real voice behavior, and a human presentation rehearsal remain
user-side validation; passing simulations do not establish those results.
