# Matched Tuya toggle experiment

This experiment runs the existing `StrategyLab` ordered **baseline** (the production
manager/scheduler) and experimental coalescing against the configured Tuya light.
No production scheduler or routes are changed. The comparison sends 2, 3, 4, and
5 concurrent in-process ASGI HTTP requests, with coalescing windows 0, 25, 50, and
100 ms. Five repetitions per configuration give 100 hardware and 100 equivalent
simulation trials. Trial order is shuffled with seed 20261130.

Every hardware trial starts at the original observed power state. Three seconds
elapse before setup and another three after setup, before the timed workload.
Setup writes, initialization reads, cooldowns, and the final audit read are outside
the timed workload and its write count. Original state is explicitly restored and
verified in `finally`, including on a failed trial. The runner stops on a failed
trial rather than silently discarding it. Its JSON is checkpointed after each trial.

The live backend was suspended during measurement and resumed afterward. The
experimental manager never starts background polling. Avoid vendor-app or manual
switch changes during reproduction. The direct adapter uses the configured LAN
address; this runner does not perform automatic rediscovery or alter device config.

Acceptance is the in-process ASGI receipt round trip, excluding browser/socket
transport. Total completion runs from the earliest request submission to the last
command's completion. Command records contain acceptance, execution-start, and
completion timestamps; batches list actual member sequence numbers and execution
timestamps. All timestamps use a monotonic clock, with a per-trial Unix-time anchor.

A **write attempt** is a call to the Tuya adapter's explicit ON/OFF operation.
It is not a packet count: TinyTuya may retransmit internally. A **confirmed state
transition** is a change between successive status observations, starting with the
verified initial state. Write acknowledgements are not treated as observations.
These are power-datapoint confirmations, not optical measurements of the lamp.
Coalesced commands complete when the batch final state is confirmed; their
intermediate logical transitions are not individually executed.

The simulation uses the existing synthetic 5 ms read / 10 ms write / 5 ms
confirmation profile. These delays are not fitted to Tuya results. It uses the
same API, scheduler, workloads, initial state, windows, repetitions, and shuffled
order. Absolute hardware/simulation timings should therefore not be expected to
match. The summary records medians, sample standard deviations, minima and maxima;
five samples per cell are insufficient for a reliable tail-latency estimate.

## Reproduction

Implementation: `fae8f29` (full hash and source SHA-256 values are in the result).
The original simulator and production baseline are inherited from `c363b8c83da85affa4e8170f1f73ba5dfda46634`.

```sh
UV_CACHE_DIR=/tmp/bean-uv-cache uv run pytest -q \
  tests/test_hardware_strategies.py tests/test_strategies.py

# Simulation only; no keys or device access needed:
UV_CACHE_DIR=/tmp/bean-uv-cache uv run python -m evaluation.compare_hardware_strategies \
  --repetitions 5 --output /tmp/bean-matched-simulation.json

# Run hardware + equivalent simulation when no other controller is using the light:
UV_CACHE_DIR=/tmp/bean-uv-cache with-secrets secrets/tuya.env -- \
  uv run python -m evaluation.compare_hardware_strategies \
  --hardware --device light --repetitions 5 --cooldown 3 --seed 20261130 \
  --output /tmp/bean-tuya-matched.json
```

For this measurement, the existing `uvicorn app.main:app --port 8000` process
(PID 56906) was paused with SIGSTOP. A wrapper waited five seconds, ran the hardware
command, and sent SIGCONT in `finally`. For a repeat, identify the current PID;
do not reuse the old PID blindly. An equivalent shell wrapper is:

```sh
# Set bean_backend_pid to the current Bean uvicorn Python process PID first.
(
  trap 'kill -CONT "$bean_backend_pid"' EXIT
  kill -STOP "$bean_backend_pid"
  sleep 5
  UV_CACHE_DIR=/tmp/bean-uv-cache with-secrets secrets/tuya.env -- \
    uv run python -m evaluation.compare_hardware_strategies \
    --hardware --device light --repetitions 5 --cooldown 3 --seed 20261130 \
    --output /tmp/bean-tuya-matched.json
)
```

SIGKILL or power loss cannot run restoration handlers; the saved `restored` field
is the evidence of successful restoration, not merely the presence of a handler.

## Saved evidence

The run crossed midnight November 30–December 1, 2026 (America/Chicago).
All 100 hardware and 100 simulation trials passed. The initial state was ON;
even bursts finished ON and odd bursts finished OFF. The original ON state was
restored and verified, and the suspended production backend resumed.

- [Full graph-ready JSON and command/batch traces](../evaluation/results/strategy-experiments/tuya-matched.json)
- [Aggregate JSON rows](../evaluation/results/strategy-experiments/tuya-matched-summary.json)
- [Raw I/O events, JSONL](../evaluation/results/strategy-experiments/tuya-matched-events.jsonl)
- [Hashes and implementation references](../evaluation/results/strategy-experiments/tuya-matched-manifest.json)

Each table cell contains five trials. Writes and confirmed transitions were
identical across all five repetitions and both environments.


| Toggles | Strategy / window | Hardware median [min–max], ms | Simulation median [min–max], ms | Writes / confirmed transitions |
| ---: | --- | ---: | ---: | ---: |
| 2 | ordered / 0 ms | 1714.6 [772.7–2435.8] | 47.6 [47.3–48.6] | 2 / 2 |
| 2 | coalesce / 0 ms | 165.1 [110.2–297.6] | 14.5 [13.9–30.8] | 0 / 0 |
| 2 | coalesce / 25 ms | 134.0 [116.6–144.7] | 39.9 [38.7–42.7] | 0 / 0 |
| 2 | coalesce / 50 ms | 278.0 [251.0–520.6] | 64.6 [64.4–66.0] | 0 / 0 |
| 2 | coalesce / 100 ms | 287.7 [232.3–2280.2] | 114.4 [114.2–120.9] | 0 / 0 |
| 3 | ordered / 0 ms | 3758.9 [1613.7–4175.8] | 71.8 [70.1–77.7] | 3 / 3 |
| 3 | coalesce / 0 ms | 416.2 [350.5–1184.7] | 25.6 [25.3–26.8] | 1 / 1 |
| 3 | coalesce / 25 ms | 401.2 [372.6–653.9] | 50.1 [49.9–51.7] | 1 / 1 |
| 3 | coalesce / 50 ms | 600.6 [505.9–686.0] | 75.5 [74.6–75.8] | 1 / 1 |
| 3 | coalesce / 100 ms | 629.3 [510.7–2766.1] | 125.7 [124.0–127.3] | 1 / 1 |
| 4 | ordered / 0 ms | 3691.7 [1641.0–5432.8] | 94.5 [93.9–95.0] | 4 / 4 |
| 4 | coalesce / 0 ms | 132.1 [128.5–2179.0] | 14.9 [14.4–15.3] | 0 / 0 |
| 4 | coalesce / 25 ms | 145.9 [134.0–281.8] | 39.6 [39.2–48.9] | 0 / 0 |
| 4 | coalesce / 50 ms | 248.1 [185.7–602.5] | 64.9 [63.7–67.0] | 0 / 0 |
| 4 | coalesce / 100 ms | 258.6 [233.6–359.6] | 114.9 [114.7–115.7] | 0 / 0 |
| 5 | ordered / 0 ms | 4234.2 [3774.0–6046.8] | 117.0 [115.3–117.7] | 5 / 5 |
| 5 | coalesce / 0 ms | 407.8 [378.9–2330.2] | 26.7 [26.2–28.7] | 1 / 1 |
| 5 | coalesce / 25 ms | 400.6 [391.1–1961.2] | 50.6 [49.8–51.3] | 1 / 1 |
| 5 | coalesce / 50 ms | 621.4 [524.1–2167.0] | 76.0 [75.1–77.0] | 1 / 1 |
| 5 | coalesce / 100 ms | 558.8 [495.1–1844.9] | 125.8 [125.2–126.2] | 1 / 1 |

The physical device supports the simulated semantic trade-off: ordered execution
confirmed every individual action; coalescing reduced writes and observed
transitions to zero for even bursts and one for odd bursts. Write reduction was
100%, 66.7%, 100%, and 80% for 2/3/4/5 toggles respectively, exactly matching these
simulation workloads. Every coalesced trial in both environments formed one batch
containing the entire burst, including at window 0. Explicit waiting therefore
provided no additional write reduction in this simultaneous-arrival workload.

Immediate coalescing reduced hardware median completion time by 10.4×, 9.0×,
27.9×, and 10.4× for 2/3/4/5 toggles; the simulation reductions were about 3.3×,
2.8×, 6.3×, and 4.4×. All hardware coalescing configurations had lower median
completion time than ordered execution. The 100 ms simulation window was slower
than ordered execution at every tested burst size: the artificial wait outweighed
the synthetic I/O savings. Thus the direction and magnitude of a speed benefit
depend on actual device delays and window size, even when write counts agree.

Hardware variability was much greater. Ordered completion ranged from 773 to
6,047 ms across workloads; coalesced completion ranged from 110 to 2,766 ms.
For four toggles, immediate coalescing had a 132 ms median but a 2,179 ms maximum;
its matching simulation ranged only from 14.4 to 15.3 ms. The saved summary also
provides sample standard deviations for each cell. These traces do not establish
the cause of slow I/O or show that every coalesced trial beats every ordered trial.

Median receipt latency per hardware configuration was 0.49–2.53 ms (largest
individual receipt 19.58 ms). Simulation medians were 0.29–1.33 ms (maximum
18.39 ms). Fast acceptance therefore does not imply fast physical execution;
these in-process measurements also exclude real HTTP network/browser overhead.

The observed 25 ms hardware medians beat immediate coalescing for some burst
sizes, but five trials per cell and broad overlapping timing ranges do not
establish an optimal window. Retain coalescing as an explicit experimental
final-state strategy. These results support its speed/write trade-off on this
one device; they do not justify silently dropping actions in the production
scheduler or generalizing reliability to other Tuya devices.

Validation: 150 relevant Python tests passed, including matched burst counts,
actual batch membership, timestamp ordering, and restoration following an
injected trial failure. Ruff formatting and lint checks passed for the new files.
