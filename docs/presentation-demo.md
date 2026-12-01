# Bean presentation demo

Allow about five minutes. Tell one story: control a light, interpret an exclusion,
accept overlapping requests, then confirm the resulting device state. Keep the
ordinary dashboard beside the live concurrency page so the audience sees the same
lights change in both.

## Set up before presenting

From the repository root, start **one server with one worker**:

```sh
uv sync --locked
BEAN_DEMO_LIVE_CALENDAR=true BEAN_DEMO_LIVE_WEATHER=true \
  uv run uvicorn evaluation.demo:app \
  --host 127.0.0.1 --port 8001 --no-access-log
```

This loads [config/devices.demo.json](../config/devices.demo.json):

| Device | Room | Starting state | Demo role |
| --- | --- | --- | --- |
| Desk | Bedroom | OFF | Individual light and conflicting command target |
| Bedside | Bedroom | OFF | Second member of the overlapping room command |
| Porch | Outside | OFF | Excluded light and independent command target |

All three are simulated lights. The JSON seeds one shared device manager at
startup; the dashboard, assistant, and concurrency pages read and change that
manager's live state. Separate servers would have separate states even if they
loaded the same JSON. Runtime device edits stay in a temporary directory; restart
the server to reload the fixture. No copying over `config/devices.json` is needed.

`BEAN_DEMO_LIVE_CALENDAR=true` reuses Bean's existing Google Calendar connection,
calendar preferences, and `.env` settings. Calendar settings and reminder
checkmarks affect your usual local preferences. `BEAN_DEMO_LIVE_WEATHER=true`
connects Austin weather (30.2672, -97.7431), sets the location to Austin and the
timezone to America/Chicago, and serves current conditions and forecasts to both
the dashboard and assistant. It uses your configured units and weather cache
(Fahrenheit and ten minutes by default). Try `What is the weather?` or
`Weather tomorrow` in the assistant.

Each integration is optional: without its flag, calendar shows disconnected or
weather shows unavailable. With both flags omitted, the simulator stays offline.
`--no-access-log` silences routine HTTP request lines; application errors still
appear.

Open two visible windows on this server:

- **Dashboard:** <http://127.0.0.1:8001/>. Swipe left from Home to Lights.
  Use the Bedroom **▸** to show Desk and Bedside individually.
- **Concurrency controls:** <http://127.0.0.1:8001/live.html?client=B>.
  Keep device controls and shared command history visible. Click **Reset devices**
  before starting; it makes all devices OFF and online and restores 200 ms delays.

Both views refresh device state once per second while visible, with no overlapping
timer requests. Hidden tabs stop polling. The macro page polls once per second
while running and every five seconds while idle. The ordinary production dashboard
keeps its five-second refresh. Use `/live.html` and
`/demo.html` for this presentation; `/experiments.html` has a separate simulated
household and does not drive these dashboard devices.

### Optional voice input

If local voice models are not installed, prepare them before the presentation:

```sh
uv sync --locked --extra voice
uv run --extra voice python scripts/setup_voice.py
```

Then start the same demo server with voice enabled, replacing the text-only server:

```sh
BEAN_DEMO_LIVE_CALENDAR=true BEAN_DEMO_LIVE_WEATHER=true \
  BEAN_VOICE_ENABLED=true uv run --extra voice uvicorn evaluation.demo:app \
  --host 127.0.0.1 --port 8001 --no-access-log
```

Either live integration also loads your usual `.env` voice settings; the explicit
shell setting above enables voice for this run.
On the dashboard, close the room detail overlay, tap Bean, then **TALK**. Allow
microphone access, speak, and pause for two seconds or tap **DONE**. The recognized
text follows the same assistant and scheduler path as a typed command. Rehearse
once with the actual microphone; type the exact phrases below if recognition
fails. Push-to-talk is enough for this demo; wake listening is optional if already
configured.

## Present the workflow

| Step | What you do | What the audience should see | What you say |
| --- | --- | --- | --- |
| 1. Control one light | Say or type `Turn on Desk` in the dashboard assistant. Close the assistant and open Bedroom's detail view. | Desk ON, Bedside OFF; the live page shows the same state and command receipt. | “A voice or text request resolves to a device and goes through the shared scheduler.” |
| 2. Interpret an exclusion | Say or type `Turn on all lights`, wait for completion, then `Turn off everything except Porch`. | Desk OFF, Bedside OFF, Porch stays ON. The exclusion command's targets omit Porch. | “Bean resolves the group, removes Porch, and controls only the remaining devices.” |
| 3. Submit overlapping commands | In the live page, reset, then set **Desk delay** to **5 seconds**. Click Bedroom **ON**. Once its receipt appears as running, click Desk **OFF** before the room command finishes. | The room command runs while the later Desk command queues. The dashboard shows Bedside turn ON, then Desk ON, then Desk OFF. | “These requests overlap in time and share Desk. Acceptance order determines execution order for the conflicting device.” |
| 4. Show independent work | While the room command is still running, click Porch **ON**. | Porch finishes while the Bedroom command is still running; Desk OFF remains queued. | “An independent light can finish without waiting for the busy room. Synchronization is per target.” |
| 5. Confirm the outcome | Wait for all three receipts to complete. On the dashboard, say or type `Check Desk`, `Check Bedside`, and `Check Porch`, one at a time. | Desk OFF, Bedside ON, Porch ON. The assistant, dashboard, and live page agree. | “The later Desk OFF request wins, Bedside keeps the room's ON result, and Porch completes independently.” |

For steps 3–4, use the live page's buttons to keep the submission order clear and
leave the dashboard's Bedroom detail view visible. Click Desk OFF and Porch ON
within the first five seconds. If Porch is submitted too late, repeat after reset;
that run demonstrates ordering but does not demonstrate independent overlap.
Use the history's actual sequence numbers, statuses, and start/end timestamps as
the evidence. An accepted receipt alone does not confirm a completed write.
The delays are simulated, so describe this as a demonstration of scheduling and
state consistency.

If you have another 30 seconds after the exclusion, try
`Turn off everything except Missing`. Bean should ask for clarification and
leave every device unchanged. This makes the interpretation boundary visible.

## Optional repeatable macro

Open <http://127.0.0.1:8001/demo.html> beside the dashboard. Explicitly select
**Desk** first and **Bedside** second; the default second choice may be Porch.
For a readable run, set both delays to **2 seconds** on the live page first, then
click **Run concurrency demo**. Keep other controls idle while it runs.

The macro checks serial execution, independent execution, group ON followed by
Desk OFF, and two toggles, using the same devices visible in the dashboard.
It resets selected devices between scenes and restores their starting power
states at the end, so its final display reflects restoration. Use the manual
workflow above when you want to pause on Desk OFF / Bedside ON. **Save results**
downloads the macro's receipts and observed timings.

Finish by waiting for pending work to complete and clicking **Reset devices**.
