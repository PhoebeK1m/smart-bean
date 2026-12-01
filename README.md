# Bean

A personal smart-home dashboard for an 800×480 touchscreen: clock, weather,
read-only Google Calendar, and local control of Smart Life / Tuya devices.
Python + FastAPI backend, plain HTML/CSS/JS frontend, and TinyTuya for direct
LAN control. Tuya Local Bridge handles discovery and local-key setup through
Smart Life QR login. No Home Assistant or Tuya developer account is required.

Ships with mock devices by default, so the full UI works with zero hardware.

## Project origin and scope

I built Bean from scratch with assistance across separate agent sessions. It is
not a fork of another assistant application. The repository's first commit is
`fabebf8` on November 6, 2026. Earlier versions of Bean in this repository are
stages of this same project, not a separate application that defines the limit
of my contribution.

My original final project proposal was an Interactive GPU Particle Physics
Sandbox. I changed to Bean because a personal touchscreen assistant is more
personally relevant and gives me software I want to use and demonstrate. The
project combines a dashboard, device discovery and LAN control, local command
interpretation, and synchronized command execution. The demonstration focuses
on typed light commands, exclusions, overlapping requests, and confirmed state;
calendar, weather and speech are supporting integrations.

### What we built and reused

Bean's application code connects and coordinates these components:

1. **Dashboard and interaction:** touchscreen views, device and room controls,
   text commands, and local voice interaction.
2. **Device integration:** discovery/setup workflows and device configuration,
   adapters, state observations, and failure reporting. TinyTuya supplies the
   Tuya LAN protocol; Tuya Local Bridge supplies pairing/local-key discovery.
3. **Command interpretation:** deterministic rules for actions, room and device
   scopes, exclusions, ordered plans, and confirmation-only fuzzy suggestions.
   This does not require an LLM or paid interpretation API.
4. **Execution and shared state:** command receipts, conflict-aware scheduling,
   per-device ownership, confirmed cache updates, browser state synchronization,
   cancellation, and timeouts.
5. **Evaluation:** synthetic fixtures, a separate sequential reference,
   controlled race regressions, parser comparisons, and recorded simulation and
   real-device experiments.

We reuse libraries for serving HTTP, device protocols, Google Calendar access,
weather data, speech recognition and speech synthesis; we did not implement
those underlying services or models. Versions and source links appear below.

### Exclusion commands

Exclusions accept `except`, `except for`, `but`, `but not`, `excluding`,
`apart from`, and `other than`. Combine excluded devices or rooms with `and`
or commas, for example:

- `Turn on all lights but porch light`
- `Turn on all lights except porch and desk and bedside lights`
- `Turn off all lights except for porch, desk, and bedside lights`

Excluded devices remain unchanged; they do not receive an opposite-state write.
Unknown or ambiguous exclusions prevent execution. An explicit action after
`but` starts another step: `Turn on all lights, but turn off porch light` turns
the porch light OFF after the first step.

### Internal experiment baselines

**`bean-concurrency-baseline` (`875bc98`) is the checkpoint before the later
concurrency changes, not the beginning of Bean development.** It already contains
the dashboard, deterministic text assistant, voice integration, device adapters,
per-device locks, and independent-device overlap built in earlier sessions.
Historical notes and commit messages that call this "pre-project" refer to that
later concurrency work; they should not be read as the origin of the whole app.

The concurrency comparison is `f824d2b` (failing regressions), `e710e0a`
(scheduling/state fixes), and `098511c` (evaluation and demo). These comparisons
show what changed within Bean. Independent-device overlap already worked at the
baseline, so the serial/concurrent benchmark is not a newly introduced speedup.

[Decision 1: offline command interpretation](docs/command-interpretation-decision.md)
compares an earlier Bean interpreter, a keyword baseline, and the expanded
grammar. The grammar adds category-safe scopes, exclusions, ordered compounds,
and confirmation-only typo suggestions; it does not replace an LLM.

See [concurrency baseline evidence](docs/concurrency-baseline.md),
[concurrency design](docs/concurrency-design.md),
[historical concurrency results](docs/concurrency-results.md), and
[demo instructions](docs/concurrency-demo.md). The submitted PDF is the project
writeup; historical repository reports provide supporting evidence.

The optional [toggle strategy experiments](docs/strategy-experiments.md) compare
fresh reads, desired-state toggles and coalescing against the existing manager.
Run the offline demo and open `/experiments.html` in two windows to choose a
strategy, inject device latency or external changes, and inspect actual receipt
order, logical transitions and physical I/O counts. The
[matched Tuya measurements](docs/tuya-strategy-experiment.md) compare ordered and
coalesced toggle bursts on the real light and in simulation.

Production `POST /api/commands` now uses a narrower policy for explicit ON/OFF
requests: the latest pending request supersedes an earlier pending request for
exactly the same device set. There is no added batching delay. Running commands
are never replaced. TOGGLE requests, partially overlapping groups, and ordered
plan/legacy operations form boundaries that coalescing cannot cross. Independent
devices still run concurrently. For example, pending ON → OFF on the same light
executes only OFF; ON → TOGGLE → OFF executes all three actions.

A discarded command has terminal status `superseded`, `superseded_by` pointing
to its replacement receipt, no execution-start timestamp, and no attempted device
write. Follow the replacement receipt (including further replacements) for the
actual outcome: superseded does not mean completed or physically confirmed.
History displays this distinction. A superseded command retains its ordering
dependency until predecessors settle. If the replacement fails or is cancelled,
the discarded request is not revived. Capacity still bounds all unsettled
receipts; a rejected request never supersedes accepted work.

The synchronous device/room endpoints and assistant plan steps stay ordered
because they promise individual results or a sequence of actions. The experiment
baseline also stays ordered, so existing measurements remain reproducible.
The toggle-coalescing experiment remains separate from this production policy.

### Technology choices

Versions below are the evaluated environment/lockfile, not claims about the
latest release. `uv.lock` is the reproducible dependency record; the project
requires Python >=3.11. The libraries support Bean's application logic; their implementations are reused.

| Technology | Evaluated version | Purpose |
| --- | --- | --- |
| [Python](https://www.python.org/) / [asyncio](https://docs.python.org/3/library/asyncio.html) | 3.12.4 / standard library | Tasks, dependencies, locks, cancellation |
| [FastAPI](https://fastapi.tiangolo.com/) | 0.162.0 | HTTP API |
| [Uvicorn](https://www.uvicorn.org/) | 0.54.0 | One backend process |
| [TinyTuya](https://github.com/jasonacox/tinytuya) | 1.20.0 | LAN device protocol |
| [Vosk](https://alphacephei.com/vosk/) | 0.3.42 macOS; 0.3.45 other platforms | Optional wake recognition |
| [Faster Whisper](https://github.com/SYSTRAN/faster-whisper) | 1.2.1 | Optional transcription |
| [Piper](https://github.com/OHF-Voice/piper1-gpl) | 1.8.0 (`piper-tts`) | Optional speech synthesis |
| HTML / CSS / JavaScript | No frontend framework | Dashboard; Node 22.17.1 for tests |
| [pytest](https://docs.pytest.org/) / [pytest-asyncio](https://pytest-asyncio.readthedocs.io/) | 9.2.0 / 1.4.1.post1 | Regression and lifecycle tests |

Other locked runtime dependencies include Pydantic 2.14.2,
pydantic-settings 2.16.2, HTTPX 0.28.1, psutil 7.2.2, google-auth 2.62.0,
google-auth-oauthlib 1.5.0, and google-api-python-client 2.201.0. Optional voice
uses PyAV 16.1.0. The discovery extra pins a Git revision in `pyproject.toml`.

### Ordering and synchronization guarantees

All backend power entry points submit to the same scheduler. Acceptance is the
non-suspending assignment of a command's ID, sequence, and device dependencies.
Conflicting commands follow that sequence; disjoint targets may overlap. A group
reserves all of its targets at acceptance, then acquires locks in sorted ID order.
Polling reads and publishes under those locks. No global execution lock or new
process per power command is used.

A room toggle turns every member OFF if all known online members are ON;
otherwise it turns them ON. Offline members do not determine the target, but
their outcomes are reported. Two toggles restore a uniformly OFF room; they do
not restore a mixed ON/OFF pattern. Physical group writes are not transactions:
partial successes and uncertain failures remain visible in the command record.

Accepted work survives a disconnected caller. Explicit cancellation is available
through the command API; it cannot undo a physical write. The scheduler drains
cancelled work before releasing its device reservations and never retries a
logical toggle automatically. Limits are 256 outstanding commands, a 30-second
execution deadline (cleanup can take longer), and 1,024 completed status records.
See the design document for precise timeout, replacement, and cache semantics.

### Tests, measurements, and offline demonstration

Submission verification is saved in
[`final-submission-verification.json`](evaluation/results/final-submission-verification.json)
and [`final-submission-audit.json`](evaluation/results/final-submission-audit.json).
These replacement records verify checkout `b8eb85a`: **784 Python tests passed
(one skipped), 67 JavaScript tests passed, and 104/104 parser cases matched**.
They are new verification results, not recovered historical logs. Historical
hardware observations and benchmark timings remain unchanged. The audit checks
saved predictions, raw hardware observations/timestamps, source hashes, and
tracked paths; the original v1 parser benchmark runner remains unavailable.

To create separate new records without replacing submitted evidence:

```sh
uv run --locked python scripts/verify_submission_evidence.py --output /tmp/bean-regressions-new.json
uv run --locked python scripts/audit_final_submission.py --output /tmp/bean-audit-new.json
```


```sh
uv sync --locked
BEAN_TEST_TUYA_HARDWARE=0 uv run pytest -q -m 'not network'
node --test tests/*.cjs
uv run python scripts/reproduce_concurrency_baseline.py
uv run python -m evaluation.run --repetitions 1000 --burst 100 \
  --seed 20261130 --max-delay 0.0002 --benchmark 9 \
  --output /tmp/bean-concurrency-results.json
uv run uvicorn evaluation.demo:app --host 127.0.0.1 --port 8001
```

The isolated demo uses synthetic devices and calendar/weather responses, stores
configuration in a temporary directory, and rejects physical-device creation.
Open port 8001 in two windows. It requires no hardware, credentials, paid API, or
LLM. The baseline reproduction uses a temporary Git archive and expects the six
original failures; it leaves the active checkout unchanged.

Measured on macOS 15.6.1 ARM64 / Python 3.12.4 at `098511c`:

| Check | Actual result |
| --- | --- |
| Full Python suite, including two live weather tests | 303 passed, 1 hardware test skipped |
| JavaScript suite | 46 passed |
| 1,000 bursts of 100 accepted commands | 100% agreement with independent reference |
| Missing commands / duplicate writes / deadlocks in those workloads | 0 / 0 / 0 |
| Two independent 200 ms power writes, nine repetitions | 205.2 ms concurrent median; 407.8 ms serial median |
| Concurrent benchmark target | <=300 ms; passed |

Raw samples, source hashes, and seed information are in
[`evaluation/results/concurrency.json`](evaluation/results/concurrency.json).
Confirmation reads are immediate in this benchmark; all scheduler overhead is
included. Existing Bean already overlapped independent devices: the benchmark
demonstrates retained concurrency against a deliberately serial baseline.

### Contributions and known limitations

Phoebe defined the product, user experience, intended command semantics and
architectural policies, directed development across separate agent sessions,
identified integration and concurrency problems, and selected the experiments
and hardware demonstrations. Agents assisted with implementation, investigation,
test fixtures, regression tests, evaluation tooling and documentation across the
application—not only the later concurrency changes. Generated code is checked
against tests and explicit requirements. Parser labels were agent-authored under
user-approved policies; they are not an independent blind human evaluation.

The guarantees cover one backend process and one event loop. Queues/history are
in memory; restarts lose them. External wall switches, vendor apps, other workers,
and maintenance scripts bypass this ownership. A stuck native device call can
delay cleanup of its own reservation. The boolean simulator does not establish
real-network timing, hardware reliability, or microphone accuracy. Optional
voice-session redesign is deferred; real speech and a human presentation rehearsal
remain unverified. The matched strategy experiment records 100 hardware trials on one physical
light and 100 simulation trials. These support the measured workloads, not
reliability claims about all devices or networks.

Before publication, perform a full content/history credential and personal-data
audit. The targeted initial path audit found no tracked credential paths, but is
not proof of secret-free history. Existing Google OAuth JSON storage is plaintext
and needs a separate migration to the encrypted-secret workflow. Older README
history contains personal examples. Existing APIs have no authentication; use a
trusted local environment. No credentials or real household fixtures are needed
for the evaluation.

## Quick start (macOS development)

Requires [`uv`](https://docs.astral.sh/uv/).

```bash
uv sync
cp .env.example .env   # edit with your location/timezone
uv run uvicorn app.main:app --reload --port 8000
```

Open `http://127.0.0.1:8000`. Four mock devices (Desk, Bedroom, Lamp, and an
always-offline Porch, to show all three visual states), grouped into rooms,
are controllable out of the box — no Tuya hardware or Google credentials
required.

Run the tests with `uv run pytest` (two tests make real calls to the
Open-Meteo weather API). Use `-m 'not network'` for offline checks; the
physical-device test is opt-in.

## Live two-window demonstration

For a five-minute presentation connecting voice/text control, exclusions, and
concurrency to the ordinary dashboard, use the [presentation workflow](docs/presentation-demo.md).
The simulator loads its shared devices from [`config/devices.demo.json`](config/devices.demo.json).

```sh
uv run uvicorn evaluation.demo:app --host 127.0.0.1 --port 8001
```

Open **http://127.0.0.1:8001/live.html?client=A**, then click **Open Window B**
and arrange the windows side by side. Both use the same backend. Device and room
buttons submit real scheduler commands; the shared history shows acceptance
order, originating window, queued/running/completed status, per-device outcomes,
and backend timestamps. The page refreshes once per second while visible.

**Two requests. The same room.** submits Bedroom ON together with Bedroom OFF or
TOGGLE, starting both HTTP requests before awaiting either receipt. The server's
actual acceptance order is shown: ON → OFF/TOGGLE ends OFF; OFF/TOGGLE → ON ends ON.
Both submissions come from the current window; the other window observes the same
history and remains free to submit its own conflicting room commands. Conflicting
device work queues even though requests are in flight concurrently.

Use each device's **Simulated write delay** and **Online** controls to create a
slow device or partial failure. **Reset devices** sets power OFF, restores online
connections and 200 ms delays, and preserves history. Configuration changes reject
pending work on their targets; reset requires all accepted work to finish.
These controls exist only on the isolated simulation backend.

Try these commands in either window:

- `Toggle bedroom lights` — one room-wide decision; a mixed room becomes all ON.
- `Which devices are offline?` — list last known offline devices without writes.
- `Turn off everything except Porch` — resolve one exact device name or ID, then
  leave it untouched. Unknown or ambiguous exceptions change nothing.

For the strongest concurrency example, set Desk's delay to 3 seconds. Send
Bedroom ON from A, then Desk OFF from B while the first command is pending.
If accepted in that order, both windows finish with Desk OFF and Bedside ON.
For the original bug, start uniformly OFF and toggle Bedroom once in each window;
both devices must finish OFF. Both operations use room semantics, not explicit
per-device toggle groups. Full rehearsal: [demo guide](docs/concurrency-demo.md).

The follow-up passed 324 offline Python tests (one hardware skip, two network
tests excluded), 58 JavaScript tests, and a Chrome check in two independent browser
contexts. Hand-labeled command fixtures are in
`tests/fixtures/assistant_demo_commands.json`. A disposable mutation check removes
the exception filter and verifies that two fixtures detect the resulting defect:

```sh
uv run python scripts/check_demo_mutation.py
```

## Repeatable concurrency demo macro

Start the isolated simulator:

```sh
uv run uvicorn evaluation.demo:app --host 127.0.0.1 --port 8001
```

Open **http://127.0.0.1:8001/demo.html** and click **Run concurrency demo**.
The same page is available from **BEAN → CONCURRENCY DEMO** on the dashboard.
It runs a serial baseline, independent commands together, an overlapping
group/individual conflict, and two group toggles. An optional ten-toggle burst
shows accepted work queuing. Each scene checks its expected result and displays
command IDs, acceptance order, status, and observed elapsed time.

The macro checks both connections first and attempts to restore their exact
starting power states afterward. **Stop & restore** cancels the macro's accepted
pending commands, waits for them to settle, then restores known states. Keep the
page open through cleanup. A lost command receipt or failed restoration is
reported explicitly; uncertain submissions are never retried automatically.
**Save results** downloads the actual run as JSON.

On the normal backend, choose two devices and explicitly enable physical control
to run the same sequence on real lights. Only those two IDs are targeted; group
scenes do not switch unselected room members. Keep other controls idle during the
demonstration. Real hardware was not exercised by the automated evaluation.

The connection/macro follow-up passed **312 Python tests** (one hardware skip)
and **58 JavaScript tests**, plus a browser run covering all five scenes and
stop/restoration. Details: [connection and demo evidence](docs/connection-and-demo.md).
Live browser timings include HTTP/status polling and are separate from the
recorded nine-run scheduler benchmark above.

## Theme and typeface

Bean switches automatically between a light palette (9am–9pm) and a dark
palette (9pm–9am), based on the clock in your configured timezone — not the
kiosk's OS theme setting. Both palettes stay monochrome/warm per the visual
spec; only which one is active changes. This isn't currently configurable
(no env var for the 9/21 boundary) since nobody's asked for that yet —
they're constants at the top of `app/static/js/app.js` if you want to move
them.

The typeface is **Shantell Sans** (bundled, `app/static/fonts/`, OFL-licensed
— same license tier as the font it replaced). It's an organic/humanist
display font: genuine handwritten warmth, but real designed capitals, so it
still holds up under Bean's all-caps, letter-spaced label style.

## Pages: swipe between Calendar Events, Home, and Lights

Bean is three horizontally-swipeable pages, **Calendar Events ← Home →
Lights**, with the clock/weather header and the `BEAN` footer staying fixed
on every page:

- **Home** (the default) shows `NEXT` and `REMINDERS` as two bordered boxes.
  `REMINDERS` shrinks to fit short lists and scrolls at the available maximum
  height. Tapping a reminder checks it off in place.
- **Calendar Events** lists every event **today** (across whichever
  calendars you've categorized `events` in Settings → Calendars) — the whole
  day regardless of current time, not just what's still ahead of now — each
  with a priority-override field. This is the only place to pin one specific
  event's priority, since Home only ever shows the single winning event.
- **Lights** is the full room/device grid (see "Rooms" below) — it no longer
  competes with `NEXT`/`REMINDERS` for space on Home, which is what makes
  always-grouping rooms (rather than only 2+ device ones) workable. Tapping
  a device/room card works as normal.

Swipe with a touch drag (or mouse drag during dev) past a short threshold to
move between pages. Taps do not change pages.
Settings (tap `BEAN`) stays reachable from every page.

## Rooms

Every device with a `room` set renders as part of that room's card on the
**Lights** page — "OFFICE", "BEDROOM", etc. — regardless of how many devices
are in it, even just one. Tapping the card body bulk-toggles every device in
it (same all-on/else-all-on convention as a physical multi-gang switch), and
shows `● ON` only when every reachable device in the room is on, `○ OFF`
when every reachable device is off, and `◐ MIXED` otherwise — offline
devices in the room are excluded from that aggregate and don't block the
others. Tapping the small **▸** in the card's corner drills into that room's
individual devices (each with the normal single-device ON/OFF card) without
leaving the page.

A device with no `room` at all still renders as its own plain card.

## Managing devices

Devices can be added, edited, and removed straight from the touchscreen — no editing
`config/devices.json` by hand required. On the **Lights** page, tap the
dashed **+ ADD DEVICE** tile to open the management screen, where you can
also remove an existing device (two-tap confirm, so a stray touch can't
delete something). Tap **EDIT** beside a device to change its name, room, or
Tuya connection details in a prefilled form. Saving preserves its Bean ID,
updates the configuration, and refreshes its status without switching power.
Existing mock devices allow name and room edits only.

The add-device form configures real **Tuya** devices. Enter your Smart Life
**User Code**, tap **DISCOVER DEVICES**, then scan and approve the QR code in
Smart Life. Bean shows login/scan progress and saves usable matches automatically
to `config/devices.json`, loading their encrypted keys into the running backend.
Choose a saved device in the **Discovered device** picker to edit its name, room,
and power datapoint. Existing names, rooms, power datapoints, and devices absent
from a scan are preserved. Discovery never switches power.

Terminal discovery remains available. After running the command below, tap
**RELOAD DISCOVERY RESULTS** to import its results and keys into the running
dashboard without restarting. Manual entry remains available. The picker shows
the last discovery time; saved devices open their existing editor instead of
creating another entry for the same physical device.

**SAVE & CHECK** saves the configuration and reads the device without switching
it. Every saved device also has a **CHECK** action: retry its current connection
and normal IP recovery without toggling its power. A missing key or unreachable
device remains visible as offline, with next steps. If the device responds but
its power datapoint is wrong, diagnostics list reported boolean datapoint IDs as
hints; verify the correct one for the model before editing it.

Existing mock configurations remain supported, but the form no longer offers
mock-device creation. Manage Devices shows connection diagnostics when a
real device is offline.

If the Lights page has more than fits in 480px, it scrolls — it's a
touch-scrollable panel, same as the management screens.

## Optional text assistant (first V2 milestone)

Set `BEAN_ASSISTANT_ENABLED=true` in `.env`, restart Bean with its usual
encrypted keys, and tap the Bean GIF at the bottom right. The BEAN wordmark
still opens Settings. The assistant is disabled by default; setting the flag
back to `false` restores the passive GIF without changing any V1 data.

The text assistant uses deterministic local command matching—no LLM or
speech dependencies required. It supports these forms:

- `What time is it?` / `Where am I?`
- `Weather` (current conditions and today's high/low)
- `Weather tomorrow` / `What's tomorrow's weather?` / `Forecast for the whole week`
- `My schedule today` / `What do I have tomorrow?` / `My schedule this afternoon`
- `Next event` / `When is my next class?` / `How much time do I have before my next meeting?`
- `Find two hours free today` / `Do I have 30 minutes free tomorrow?`
- `List devices` / `Is Desk Lamp on?` / `Turn off Desk Lamp`
- `Turn off bedroom lights` / `Turn bedroom lights on`
- `Turn off all devices in Bedroom` / `Turn on room Bedroom`

Use configured device names, IDs, or `Room Device Name`; likely typos request
confirmation. Duplicate names prompt a choice before acting. Commands set ON/OFF or toggle devices/groups, reuse
V1's device service and rediscovery, and read back status before reporting
success. Fully resolved compound commands execute in written order, with all
clauses validated first. Unknown wording and arbitrary tool names are not
executed. Closing the panel clears its text but does not undo a submitted
device command. A timeout means the action may have executed; check status
before repeating it. There is no conversational memory or transcript storage.

Room commands match the entire room tag, ignoring capitalization and excess
whitespace. `Bedroom lights` selects classified lights; `everything in Bedroom`
includes supported devices in that room. Set **Device category** and optional
**Light type** in the device editor. Unclassified devices remain controllable by
name/ID, but relevant category commands request classification. Names do not
determine category. Ambiguous device/room/category references request clarification;
an explicit ID selects the device. Each device is read back
individually, with independent members allowed to overlap. Partial failures and unsupported
devices are reported, never silently counted as successful. No automatic retries.

More command phrases (spoken or typed):

- “Turn off all lights”, “turn on all devices”, “switch everything off”, “lights on”.
- “Could you please power on Desk Lamp?” or “set bedroom lights to off”.
- “Enable Desk Lamp” / “disable Desk Lamp” (power ON/OFF, not configuration changes).
- “Show my calendar”, “what's on my calendar tonight?”, “am I busy on Monday?”
- “Show my schedule this week”, “next week”, “this weekend”, or “day after tomorrow”.
- “What's next?”, “when is my next appointment?”, “when am I free tomorrow?”, “find an hour free on Monday”.

Global `lights` selects classified lights; `devices` / `everything` selects all
switch-capable devices. Exclusions work with ON/OFF and can name devices, rooms,
or categories. “Turn on all lights except the desk lamp” leaves it unchanged;
“turn on all lights, but turn off the desk lamp” explicitly turns it OFF afterward.
Unknown/ambiguous exclusions change nothing. Fully excluded selections are
reported no-ops. Repeated targets within a step are deduplicated; “toggle the desk
lamp twice” remains two actions. `Only` requires clarification. Brightness,
delayed/conditional actions and cross-message context are unsupported.

Schedules default to today. Weekdays mean the next occurrence, including today;
calendar weeks run Monday–Sunday and weekends Saturday–Sunday (including the
current weekend on Sunday). Multi-day results include dates. “This week” includes
earlier days of the current week. These calendar ranges differ from the weather
forecast's rolling seven days. Free-time queries remain single-day searches;
“when am I free” defaults to slots of at least one hour.

Schedule queries read only calendars marked **Events**, with complete
pagination and event end times. Free-time searches use 9 AM–5 PM (noon–6 PM
for `this afternoon`, 6 PM–midnight for `tonight`), exclude elapsed time, merge overlapping busy intervals,
and treat all-day busy events as blocking their date range. Declined/cancelled
events do not block time; events marked free remain visible without blocking.
Missing calendar data is reported as unavailable, never as an empty schedule.
Class/meeting queries match those words in titles over the next seven days;
they do not infer that an arbitrary course code is a class.

The additive API is `GET /api/assistant/v1/status` and
`POST /api/assistant/v1/message` with `{"message": "Weather"}`. Results contain
`status`, `text`, `tool`, `data`, and optional clarification choices. Arguments
are validated and adapters are allowlisted. Device requests share the central
scheduler; non-device requests retain a single-request busy guard.
`BEAN_ASSISTANT_TIMEOUT` defaults to 30 seconds; an accepted device command
continues if its assistant caller times out. Responses include a `plan_id` for
`GET` / `DELETE /api/commands/plans/{plan_id}` status and cancellation; later
stages stop after a failed or cancelled stage. No history, raw device
configuration, decrypted keys, or calendar descriptions are sent to an AI
service or stored in assistant logs. Existing calendar/weather internet calls
remain unchanged. This introduces no authentication system; keep Bean on its
trusted local network as before. Browser requests must originate from Bean.

LLM inference and open-ended conversation are intentionally out of scope;
Bean uses deterministic commands. Dell performance benchmarks still need to
be run. V1 routes, saved settings, pairing, and touchscreen controls are unchanged.

Tomorrow/week forecasts reuse Open-Meteo and the configured location, timezone,
and temperature unit. “Week” means **seven dates starting today**, not the next
calendar week. Each date includes condition, high/low, and precipitation chance.
The additive `GET /api/weather/forecast` endpoint caches complete forecasts for
the configured weather TTL and refreshes on local date rollover. Missing or
outdated data is unavailable, not guessed. The existing current-weather widget
and `/api/weather` contract are unchanged. See [Open-Meteo daily forecast fields](https://open-meteo.com/en/docs).

### Optional push-to-talk and spoken replies

Install the project-local extras and download the English models once:

```sh
uv sync --extra voice
uv run --extra voice python scripts/setup_voice.py
```

Then set `BEAN_ASSISTANT_ENABLED=true` and `BEAN_VOICE_ENABLED=true` in
`.env`, and restart with the voice extra (keep your usual secret wrapper):

```sh
with-secrets secrets/tuya.env -- uv run --extra voice uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Open **http://localhost:8000** on the machine running Bean, refresh, tap the
GIF, then **TALK**. Allow microphone access and speak: a **two-second pause**
after detected speech finishes the recording and submits it automatically.
You can still tap **DONE** to send immediately. Capture stops after 15 seconds;
if no speech was detected, it discards the recording instead of submitting silence.
Pause detection uses a local audio-level threshold, with no additional model or
cloud calls. It ignores brief clicks and initial silence, but background noise
can delay submission and very quiet speech may need **DONE**.
**STOP**, closing the panel, or hiding
the browser tab discards recording/stops playback. Continuous wake listening
requires the separate explicit opt-in below.
Recognized speech submits automatically, including device and room commands;
there is no transcript-review step. Check the displayed “Heard” text if a request
was misrecognized. Ambiguous device names still require choosing a device,
and unknown names/tags change nothing. The same text grammar and device verification
apply. **Spoken replies** can be unchecked; text remains visible if sound fails
or browser autoplay is blocked. Select your USB microphone/speaker in browser
and OS settings. Audio comes from the browser's machine, not necessarily the server.

Browser microphone access requires a secure context: localhost/127.0.0.1 or
HTTPS. A remote `http://192.168.…` page cannot capture audio; don't disable
browser security to bypass this. Windows kiosk use on localhost is supported
by the design; actual Dell microphone/speaker and latency testing remains required.
See [browser microphone requirements](https://developer.mozilla.org/en-US/docs/Web/API/MediaDevices/getUserMedia).

The experimental CPU candidates are [faster-whisper](https://github.com/SYSTRAN/faster-whisper)
(MIT) with [tiny.en weights](https://huggingface.co/Systran/faster-whisper-tiny.en)
(MIT), and [Piper](https://github.com/OHF-Voice/piper1-gpl) (GPL-3.0-or-later).
Piper's [LJ Speech medium voice card](https://huggingface.co/rhasspy/piper-voices/blob/main/en/en_US/ljspeech/medium/MODEL_CARD)
identifies a public-domain training dataset; the voice repository is MIT-labeled.
Engine and model licenses are separate; retain their notices if redistributing,
including Piper's GPL obligations. This is an English-only trial, not a final
Dell model selection. [CTranslate2](https://opennmt.net/CTranslate2/installation.html)
supports Windows x64 and macOS ARM64; Windows may need Microsoft's VC++ runtime.
Piper publishes Windows x64 and macOS wheels. No system packages are installed
by the setup script. Downloads live under ignored `models/`, outside static assets.

Normal recognition/synthesis loads only local model files and makes no cloud
voice calls. `BEAN_STT_MODEL` and `BEAN_TTS_MODEL` select local paths; this
milestone supports English eSpeak-based Piper voices only. Defaults are in
`.env.example`. `BEAN_TTS_PITCH_SEMITONES=3` raises the existing voice by
three semitones for a brighter sound, with speed controlled independently.
Set it to `0` for the original
voice, or tune between `-6` and `6`, then restart Bean. No additional model or
speech dependency is required for these adjustments. `BEAN_TTS_SPEED=1.7` makes replies approximately
70% faster than the model's normal pace; `1.0` restores its normal pace
(supported range `0.75`–`2.0`). Restart after changing it. This controls speaking
rate, not recognition latency. The server retains neither audio nor transcripts on disk.
New endpoints are `POST /api/assistant/v1/transcribe` (mono PCM WAV, max 15s/2MB)
and `POST /api/assistant/v1/speak` (`{"text":"…"}`, max 1200 characters).
They enforce the same origin policy as text; there is still no authentication.
Keep Bean on a trusted LAN, never expose it publicly. Stopping playback does
not undo a submitted device command; no automatic action retries occur.

Speech runs one job at a time in a separate, killable worker, with two inference
threads and a default 45-second timeout (`BEAN_VOICE_TIMEOUT`). Models reload
per job for failure isolation, so cold-start latency is included every time.
Missing packages/models or a failed worker leave the text assistant and V1
available. Set `BEAN_VOICE_ENABLED=false` to remove voice controls without
changing any saved devices or calendars. Voice is disabled by default.

Run this synthetic, no-device-action smoke test on the Dell:

```sh
uv run --extra voice python scripts/test_voice.py
```

It reports cold STT/TTS times without recording or playing audio. Before
considering deployment validated, also test real speech, permission denial,
unplugged microphone/speaker, offline operation, and dashboard responsiveness
on the Dell; record its RAM capacity and peak memory/CPU in Task Manager.

### Optional “Hey Bean” activation (no LLM)

```sh
uv sync --extra voice
uv run --extra voice python scripts/setup_wake.py
```

Restart Bean with `--extra voice`, open the GIF panel, and check **Listen for
“Hey Bean”**. This checkbox is **off on every page load**, never saved. Wait
for **MIC ON**, say “Hey Bean”, then wait for **LISTENING** before saying your
command. The normal two-second pause submits it automatically. The wake phrase
and command are two separate utterances; continuous “Hey Bean turn off…” is
not supported yet. Wake listening resumes when reply playback begins: say
“Hey Bean” to stop the reply, wait for LISTENING, then give your next command.
Wake detection still pauses during command recording and processing.
Browser echo cancellation is requested, but speaker bleed-through can still
cause false activations; test with your microphone and speaker placement.

You can close the assistant panel: the wake toggle stays enabled, and hearing
“Hey Bean” opens the panel automatically. The footer toggle is always visible:
**MIC OFF · TURN ON** enables listening, and the on/paused state lets you switch
it off without reopening the panel. If voice is unavailable, it remains visible
but disabled. The footer toggle and panel checkbox stay synchronized. Wake
listening automatically re-arms after each command and spoken reply; no second
toggle is needed. It still waits for “Hey Bean” before recording another command.
Listening pauses while
Settings/another overlay is open or the browser tab is hidden, then resumes
when you return. Closing the panel still cancels an active request recording
or playback, but not your wake opt-in. Uncheck the checkbox, use the footer off
button, press STOP in the panel, or reload/leave the page to disable wake.
The toggle is not saved across page loads. It does not restart itself
after a connection error; re-enable the checkbox. TALK and typing remain available.
One browser can hold a wake session at a time. While enabled, the browser
automatically renews the connection every 25 minutes, before the backend's
30-minute worker limit. There is a brief listening gap during renewal. Keep
Bean open on an awake device; closing the browser, OS sleep, or browser
suspension prevents listening—this is not a system background service.

This experimental detector uses [Vosk](https://github.com/alphacep/vosk-api)
(Apache-2.0) with its [40 MB small US-English model](https://alphacephei.com/vosk/models)
(separately Apache-2.0), restricted to “hey bean” and unknown speech. It is a
small constrained-grammar recognizer, **not** a custom-trained wake-word model
and not continuous Whisper transcription. Vosk documents roughly 300 MB
runtime memory for small models; measure the actual Dell before relying on
that estimate. [Platform support](https://alphacephei.com/vosk/install) includes
Windows x64 and Apple Silicon; the project pins macOS 0.3.42 (last published
macOS wheel) and Windows/Linux 0.3.45. No system-wide install is needed.

While enabled, mono 16 kHz PCM streams to **your Bean server** over same-origin
`/api/assistant/v1/wake`; it is neither saved nor sent to a cloud service. Only
ready/wake events return, not ambient transcripts. A separate worker is killed
on disconnect/error/timeout, and inbound size/rate and concurrent sessions are
bounded. Localhost or HTTPS is required for microphone access. Keep the server
on a trusted LAN; wake words are not authentication. TV/background speech may
false-trigger, and device commands auto-execute: test in your room and leave
wake off if false activations occur. No claims of measured real-microphone
accuracy or Dell performance are made yet.

`uv run --extra voice python scripts/test_wake.py` checks a synthetic “Hey Bean”
without opening a microphone, playing audio, or controlling devices.

## Calendars, priority, and reminders

Tap **BEAN** in the footer to open **Settings → Calendars**. Every calendar
on your connected Google account is listed there; assign each one a
category:

- **Events** — candidates for the dashboard's single `NEXT` slot. Give each
  events-calendar a **priority** (1 = highest). The event shown as `NEXT` is
  chosen by **start time first, priority only to break ties**. An earlier event
  from a priority-2 calendar beats a later event from a priority-1 calendar;
  an empty calendar never hides another calendar's events. Setting a
  **priority override on one specific event** replaces its calendar priority
  for same-time ties; it does not move a later event ahead of an earlier one.
  This happens on the **Calendar Events**
  page (swipe right from Home, or tap `NEXT`) — not in Settings anymore,
  since that's where you can actually see the individual events to pin.
- **Reminders** — everything from these calendars **due today** (not a
  multi-day window) shows as a checklist in `REMINDERS` on Home. An item due
  yesterday and never checked off just stops appearing once the day passes —
  no overdue carry-over. Checking one off is **local to Bean only** — it is
  never written back to Google, so Bean's Google Calendar access stays
  strictly read-only (per the original spec). That also means a reminder
  checked on Bean won't show as done in Google Calendar/Tasks on your phone,
  and vice versa.
- **None** (the default) — the calendar is ignored entirely.

All of this — category, priority, per-event overrides, and which reminders
are checked — lives in `config/calendar_prefs.json` (gitignored, like
`devices.json`). If that file doesn't exist yet, Bean defaults to treating
`primary` as the sole events-calendar at priority 1, so a fresh install still
shows a sensible `NEXT` before you've configured anything.

## Configuration

Non-secret settings are environment variables, read from `.env` (copy
`.env.example`). Device keys come from SOPS-encrypted `secrets/tuya.env`
through `with-secrets`, not from plaintext `.env`:

| Variable | Meaning |
|---|---|
| `BEAN_LOCATION` | Free-text label shown nowhere critical, just for your own reference |
| `BEAN_LATITUDE` / `BEAN_LONGITUDE` | Drives the weather lookup |
| `BEAN_TIMEZONE` | IANA zone (e.g. `America/Chicago`) — drives the clock, date, and calendar time display |
| `BEAN_UNITS` | `fahrenheit` or `celsius` |
| `BEAN_DEVICE_POLL_INTERVAL` | Seconds between background device-state polls |
| `BEAN_TUYA_DISCOVERY_TIMEOUT` | LAN recovery scan duration, default 10 seconds (1–30) |
| `BEAN_TUYA_RECOVERY_COOLDOWN` | Minimum time between recovery attempts, default 30 seconds |
| `BEAN_WEATHER_CACHE_MINUTES` | How long a weather response is cached before refreshing |
| `BEAN_TUYA_KEY_*` | Device keys created by discovery; injected by `with-secrets` |

## Devices

The easiest way to add or remove a device is from the touchscreen itself —
see "Managing devices" above. This section covers the underlying file, which
you can also hand-edit if you prefer.

Device config lives in `config/devices.json` (gitignored). It contains device
IDs, LAN addresses, protocol versions, and key variable names, never actual
local keys. If it doesn't exist, Bean falls back to the committed
`config/devices.example.json`, which defines the four mock devices; the file
is created automatically (seeded from that example) the first time you add a
device through the UI.

A mock entry looks like:

```json
{
  "id": "desk",
  "name": "Desk",
  "type": "mock",
  "capabilities": ["switch"],
  "room": "OFFICE",
  "initial_on": false
}
```

A real plug looks like (replace the placeholders with discovery output):

```json
{
  "id": "desk",
  "name": "Desk",
  "type": "tuya",
  "capabilities": ["switch"],
  "room": "OFFICE",
  "dev_id": "YOUR_TUYA_DEVICE_ID",
  "address": "192.168.1.50",
  "local_key_env": "BEAN_TUYA_KEY_EXAMPLE",
  "version": 3.3,
  "switch_dps": 1
}
```

`room` is optional — leave it out (or add it to no devices at all) and the
dashboard shows a flat, ungrouped grid, same as before this field existed.

### Discover devices with Tuya Local Bridge

The optional `discovery` extra pins
[`Vortitron/tuya-local-bridge`](https://github.com/Vortitron/tuya-local-bridge)
to a tested source revision. Its QR login retrieves local keys and its LAN
scanner matches addresses by device ID. Discovery runs when requested;
the running dashboard uses TinyTuya without cloud calls. The separate
`make-all/tuya-local` Home Assistant integration is not used.

1. Pair the plug/lamp in Smart Life first. Run discovery on the same LAN as
   the devices, without guest-network isolation. In Smart Life, find **Me →
   Settings → Account and Security → User Code**.
2. Have `sops`, your existing age key, and `with-secrets` available. For discovery
   in the UI, start Bean with the optional discovery dependencies:

   ```bash
   uv run --extra discovery uvicorn app.main:app --host 0.0.0.0 --port 8000
   ```

   Open **BEAN → DEVICES → + ADD DEVICE**, enter the User Code, and tap
   **DISCOVER DEVICES**. If encryption is not configured, expand **First-time
   encryption setup** and enter your existing public age recipient. Scan the QR
   in Smart Life and approve. Keep the page open to follow progress, or reopen
   the form to resume; **CANCEL DISCOVERY** stops the worker.

   The original terminal command also works (replace the placeholder with your
   **public** age recipient):

   ```bash
   uv run --extra discovery python scripts/discover_tuya.py --age YOUR_AGE_PUBLIC_RECIPIENT
   ```

   Your dotfiles `.sops.yaml` contains that public recipient. On a machine
   with `age-keygen`, you can also read it with
   `age-keygen -y ~/.config/sops/age/keys.txt`. Do not generate a replacement
   private key. If this project's `.sops.yaml` or `SOPS_AGE_RECIPIENTS` already
   specifies the recipient, omit `--age`. Subsequent scans can also reuse the
   recipient from the existing encrypted Tuya key file.
3. Enter the User Code, scan the terminal QR using Smart Life, and approve.
   The bridge listens for broadcasts for 18 seconds. It reports matched,
   cloud-only, and LAN-only counts. Only matches with a key and a recognized
   protocol are usable; cloud-only devices may be offline or on another
   subnet, while LAN-only devices may belong to another account or lack a
   usable cloud key.
4. Discovery saves keys encrypted in `secrets/tuya.env`; the terminal helper also
   prints non-secret Bean entries. Both flows merge usable matches into
   `config/devices.json` by physical device ID, updating addresses, protocol
   versions, and key references while keeping existing IDs, names, rooms,
   power datapoints, and unmatched devices. Discovery also
   writes the picker catalog to ignored `config/discovered_devices.json`, with
   a discovery timestamp and allowlisted connection fields, never raw keys. The
   login session stays in memory. Re-running merges refreshed keys with
   existing keys, so devices absent from a scan are not lost. No switch commands
   are sent. A scan with no usable matches leaves previous files unchanged.
5. UI discovery imports the saved devices and keys immediately. After terminal
   discovery, tap **RELOAD DISCOVERY RESULTS** in the form to do the same without
   restarting Bean. Keys are loaded through `with-secrets` into process memory;
   neither the API nor the catalog returns plaintext keys. On later server
   starts, inject the keys as usual so saved devices connect immediately:

   ```bash
   with-secrets secrets/tuya.env -- \
     uv run --extra discovery uvicorn app.main:app --host 0.0.0.0 --port 8000
   ```

6. Choose a saved device in the picker, verify its name/room and power datapoint,
   then **SAVE & CHECK**. The **Key variable** is the printed `BEAN_TUYA_KEY_…`
   name, not the secret. Already-saved devices open their existing editor.

Start with one plug and test on/off. Bean supports one boolean power
datapoint per configured device: the default is `1`, but some lamps use
`20`. Discovery does not identify the power datapoint; use your device's
documented mapping and set **Power datapoint** accordingly. Brightness,
color, battery sensors, and hub sub-devices are not implemented here.

If a device is re-paired, run discovery again in the UI, or run the terminal
command and reload its results in the UI to refresh the key without a restart.
If its address changes, Bean attempts local rediscovery automatically.
Missing injected keys leave devices visible but offline.
Old Home Assistant entity entries must be replaced with the new Tuya fields;
there is no automatic mapping from an entity ID to a physical device ID.

V1 supports the `switch` capability. The `SmartDevice` base class
(`app/devices/base.py`) is written so brightness/color/fan-speed can be
added per-device later without changing the API shape.

### Automatic IP recovery

On a connection error, Bean runs a bounded local UDP scan, matches the exact
paired device ID, and authenticates candidate addresses using the existing
key and protocol. Only a uniquely verified address is saved atomically to
the existing configuration. Keys and protocol versions are never changed.
Concurrent devices share a scan; recovery has a 30-second cooldown. No cloud
login or periodic scanning is involved. Authentication and datapoint errors
do not trigger scans. If more than four addresses claim one ID, recovery fails
safely rather than probing an unbounded number of candidates.

Status reads get one retry. Failed ON/OFF commands first read the recovered
state and resend the explicit target only if necessary; no raw toggle command
is replayed. Candidate verification has an eight-second deadline. Scanning
runs in a subprocess that is stopped on timeout or cancellation; isolated
status-only socket workers finish with bounded TinyTuya socket retries.

Recovery errors appear in **Manage Devices** and in sanitized backend logs.
On macOS, check **System Settings → Privacy & Security → Local Network** for
the app launching Bean. Neither rediscovery nor a correct key bypasses local
network restrictions. Restart Bean after manually editing device configuration.

Implementation follows the attached specification using flat modules under
`app/devices/`; resolver methods are internal rather than a new public API.
TinyTuya is pinned to 1.20.0 for the broadcast adapter; `psutil` is a runtime
dependency so recovery works without the optional cloud discovery extra.

Automated recovery tests use simulated advertisements and socket responses.
The opt-in hardware test uses a temporary stale-address configuration, verifies
authenticated recovery and persistence, and checks that a new manager uses the
saved address without scanning. It only reads status; your real configuration
and plug's power state stay unchanged. Stop Bean first, then run:

```bash
BEAN_TEST_TUYA_HARDWARE=1 with-secrets secrets/tuya.env -- \
  uv run pytest tests/test_tuya_hardware.py -q
```

If multiple Tuya devices are configured, also set `BEAN_TEST_TUYA_DEVICE_ID`
to the Bean ID of the plug to test. No router changes or re-pairing are needed.

## Google Calendar (read-only)

Bean never creates, edits, or deletes events — scope is
`calendar.readonly`. One-time setup, done in a browser:

1. In the [Google Cloud Console](https://console.cloud.google.com/), create
   a project, enable the **Google Calendar API**, and configure the OAuth
   consent screen (External, Testing mode is fine — add your own Google
   account as a test user).
2. Create an **OAuth client ID** of type **Desktop app**. Download the JSON
   and save it as `secrets/google_credentials.json` (gitignored — create the
   `secrets/` folder if it doesn't exist).
3. Run the one-time consent flow:
   ```bash
   uv run python scripts/setup_google_calendar.py
   ```
   This opens a browser, asks you to approve read-only calendar access, and
   writes `secrets/google_token.json`. Bean refreshes this token
   automatically at runtime — you only do this once.

Until both files exist, the dashboard shows `CALENDAR NOT CONNECTED`, and
every other part of Bean keeps working normally. Once connected, use
Settings → Calendars (see "Calendars, priority, and reminders" above) to
choose which of your calendars Bean actually uses.

## Windows 11 deployment

1. Install [`uv`](https://docs.astral.sh/uv/) for Windows.
2. Copy this project to the OptiPlex, then from the project folder:
   ```powershell
   uv sync
   copy .env.example .env   # edit it
   ```
3. Complete the Google Calendar setup above (step 3 needs a browser — easiest
   to run directly on the OptiPlex once it has a display, or run it on your
   Mac and copy the resulting `secrets/` folder over).
4. Start Bean with the one documented command: double-click `run_bean.bat`
   (or `uv run uvicorn app.main:app --host 0.0.0.0 --port 8000`).
5. Point the touchscreen browser at `http://localhost:8000` in kiosk mode,
   e.g. with Edge:
   ```powershell
   msedge --kiosk http://localhost:8000 --edge-kiosk-type=fullscreen --no-first-run
   ```
   To launch both automatically at login, put a shortcut to `run_bean.bat`
   and the `msedge --kiosk ...` command in
   `shell:startup` (or wire up Task Scheduler).

## API

```
GET    /api/devices
GET    /api/devices/{id}
POST   /api/devices              create a device (mock or Tuya LAN device)
DELETE /api/devices/{id}
POST   /api/devices/{id}/on
POST   /api/devices/{id}/off
POST   /api/devices/{id}/toggle
POST   /api/devices/{id}/check       read/recover connection without switching power
GET    /api/device-setup/discovered  allowlisted discovery suggestions; no key values

POST /api/rooms/{room}/on|off|toggle   bulk-command every device in a room

POST   /api/commands                 accept structured device/room command (202)
GET    /api/commands/{id}            status and per-device outcomes
DELETE /api/commands/{id}            request cancellation (202)
GET    /api/commands/plans/{id}      ordered assistant plan and child commands
DELETE /api/commands/plans/{id}      cancel remaining plan stages (202)

GET  /api/weather

GET  /api/calendar/next
GET  /api/calendar/calendars           your Google calendars + category/priority
POST /api/calendar/calendars           save category/priority assignments
GET  /api/calendar/upcoming            merged upcoming events (for per-event priority)
POST /api/calendar/events/{id}/priority
GET  /api/calendar/reminders
POST /api/calendar/reminders/{id}/check

GET  /api/meta             location/timezone/units/current time
GET  /api/status           diagnostic snapshot of each integration
```

Every integration fails independently: a dead weather API, an unreachable
plug, or a broken calendar token all degrade gracefully (`available: false`
/ `online: false` fields) instead of taking down the rest of the dashboard
or returning a 500.

## Verification scope

Results must be read with their evaluated revision:

- [Concurrency results](docs/concurrency-results.md) and
  [saved output](evaluation/results/concurrency.json) describe the historical
  simulated stress run and serial/concurrent timing comparison.
- [Parser results](evaluation/interpretation/results.json) preserve predictions,
  operation checks and timing samples for the recorded parser implementation;
  they are not a timing measurement of every later revision.
- [Matched hardware results](docs/tuya-strategy-experiment.md) preserve the
  real-light observations and matching simulation, including source hashes and
  reproduction instructions.

The default isolated demo needs no private credentials, paid services or personal
calendar data. Keep live calendar/weather flags unset for that demo. Rehearse
from a fresh server start and use the committed synthetic device registry. A new
test run or benchmark produces new evidence; do not overwrite historical records
or present their counts as validation of a different revision.
