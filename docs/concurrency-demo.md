# Reproducible final demonstration

Run from the repository root. Install dependencies with `uv sync --locked`.
Use one backend worker. No paid APIs, LLM, credentials, microphone, or physical
devices are required for this demonstration.

For a one-click version, start the backend below and open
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
