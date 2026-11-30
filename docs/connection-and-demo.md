# Device connection and demo follow-up

This follows the evaluated concurrency implementation and documentation at
`0780ca1`. The original `bean-concurrency-baseline` tag is unchanged. No remote
push, physical-device control, real cloud login, or credential rotation was
performed during this follow-up.

Connection implementation and regression tests: `7d8f704`. The following macro
commit contains its browser client, API fixture tests, and recorded browser run.

## Connection flow

The discovery command still owns Smart Life QR login and encrypted-key handling.
After saving encrypted keys, it now writes a private local catalog at
`config/discovered_devices.json`. This ignored file contains only allowlisted
configuration fields and a timestamp. The dashboard's discovered-device picker
uses it to prefill connection details, mark already-added devices, and indicate
whether the running backend has loaded the corresponding key variable. It never
returns the key value. Rerun discovery after re-pairing or when saved suggestions
are stale; reload is a catalog read, not a new LAN scan.

**SAVE & CHECK** retains the existing save-and-observe behavior and makes the
outcome explicit. The new **CHECK** action calls `POST /api/devices/{id}/check`:
it uses the manager's existing read/publication lock, invokes normal authenticated
IP recovery if needed, and sends no power write. A 30-second request deadline
can extend while native socket cleanup drains. Failures are sanitized. Missing
power datapoints include numeric boolean datapoint suggestions, without exposing
the device's raw payload or claiming to know which boolean controls its light.

New duplicate Tuya IDs are rejected during both add and edit under the existing
configuration lock. This matters for concurrency: separate Bean aliases for one
physical target would otherwise have separate scheduler ownership. Simultaneous
adds are tested. Existing manually created aliases are not silently removed;
consolidate any such configuration before relying on per-physical-device ordering.
Failed configuration writes no longer leave a newly registered resolver behind.

No application architecture or dependency stack was replaced. Guided setup still
requires the existing SOPS/age tools and an explicit backend restart after new
keys are saved. It does not turn the browser into a credential storage system.

## Demo macro

Run `uv run uvicorn evaluation.demo:app --host 127.0.0.1 --port 8001` and open
http://127.0.0.1:8001/demo.html. The dashboard also links to the macro through
**BEAN → CONCURRENCY DEMO**. The simulator never reads the household discovery
catalog or accepts physical-device configuration.

The macro is an API client, implemented in `app/static/js/demo-macro.js`; all
power requests go through ordinary `POST /api/commands`. Each scene first sets
both selected devices OFF, then checks these independently specified outcomes:

| Scene | Submission pattern | Expected state |
| --- | --- | --- |
| Serial baseline | A ON and await; B ON and await | A ON, B ON |
| Independent commands | Accept A ON and B ON before waiting | A ON, B ON |
| Overlapping commands | Accept group ON, then A OFF | A OFF, B ON |
| Two group toggles | Accept two explicit group toggles | A OFF, B OFF |
| Optional burst | Accept ten A toggles before waiting | A OFF, B OFF |

Group scenes use explicit IDs, so no unselected room members are affected. This
is separate from room-wide toggle semantics already covered by the regression
suite. On the normal backend, physical targets require the page's explicit opt-in.
The default simulator requires no extra packages, account, hardware, or internet.

The macro records actual acceptance sequences, receipts, outcomes, and elapsed
times. Presentation mode keeps controls, state, and timing visible; JSON export
preserves a run. It checks both connections before writing, stops after a failure,
and attempts to restore the original ON/OFF mixture with explicit state-setting
commands. Stop cancels only this macro's accepted pending commands and waits for
them to settle before restoring. A missing receipt prevents restoration because
the unobserved command may still execute. No toggle is automatically retried.

Keep the page open and other controllers idle until cleanup completes. A closed
tab cannot run later steps or cleanup; commands already accepted still belong to
the backend. Restart durability, concurrent configuration edits, external control,
and physical network timing are outside the macro's demonstration contract.

## Actual validation

Commands run on macOS 15.6.1 ARM64 / Python 3.12.4 / Node 22.17.1:

```sh
BEAN_TEST_TUYA_HARDWARE=0 uv run --no-sync pytest -q
node --test tests/*.cjs
```

Results: **312 Python passed, 1 hardware test skipped in 3.16 seconds**;
**58 JavaScript passed**. The full Python run included the two live weather tests.
New checks cover catalog field filtering, missing/malformed catalogs, duplicate
physical targets, concurrent addition, failed-save cleanup, connection checks
under command ownership, datapoint suggestions, stale picker responses, macro
expected states, cancellation, rejected/unknown submissions, and restoration.
Changed Python files pass Ruff 0.17.6 format and `E4,E7,E9,F,I` checks.

The browser script was extended and exercised against the isolated backend:

```sh
uv run --no-project --with playwright==1.65.2 python \
  scripts/check_concurrency_demo.py \
  --browser '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' \
  --output /tmp/bean-connection-demo.json
```

Chrome 158.0.8127.88 passed the existing two-window cases, a connection check that
preserved power, synthetic discovery prefilling, all five macro scenes, and a
second run stopped during execution that restored initial state. No JavaScript
errors were observed. See the retained
[browser report](../evaluation/results/connection-demo-browser.json).

That browser run observed **419.7 ms serial / 231.7 ms concurrent** for the
two-device scenes. These are single live-client measurements including HTTP and
status polling; they are not a new nine-run benchmark or stress evaluation. The
original 1,000-burst and benchmark evidence remains tied to commit `098511c` in
`evaluation/results/concurrency.json`. The earlier six-slide PDF documents that
milestone, not these later connection/UI changes. Real pairing and physical-light
behavior remain to be rehearsed on the intended hardware.
