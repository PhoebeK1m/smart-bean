# Bean final submission evidence

The evidence supports a deterministic parser for the evaluated synthetic commands and ordered device execution within one backend process. It includes two small real Tuya trials. It does not establish arbitrary-language accuracy, independent-device concurrency on hardware, or repeated voice interactions during execution.

The accompanying `evaluation/results/submission-evidence.json` contains nine graph datasets, raw timing samples, provenance, units and caveats. It is an extraction of saved measurements. The new regression checks are separately recorded in [submission verification](https://github.com/PhoebeK1m/smart-bean/blob/9ac7adedaed3201fb5cb540270b96ed12a7ad3de/evaluation/results/submission-verification.json); no hardware or performance benchmark was rerun for this report.

## Provenance and changes

| Role | Commit and evidence |
| --- | --- |
| Genuine project starting point | [`875bc98`](https://github.com/PhoebeK1m/smart-bean/commit/875bc983dc8fb58f7a36419c7c20125082969844), tag `bean-concurrency-baseline`; existing work, not a new concurrency contribution |
| Failing concurrency regressions | [`f824d2b`](https://github.com/PhoebeK1m/smart-bean/commit/f824d2b06635dd0f963c8b177c74ca31c004e6b1); production unchanged from starting point |
| Scheduler and state fixes | [`e710e0a`](https://github.com/PhoebeK1m/smart-bean/commit/e710e0a5701df9fb39c7db143b4e4e29f968514d); [diff](https://github.com/PhoebeK1m/smart-bean/compare/f824d2b06635dd0f963c8b177c74ca31c004e6b1...e710e0a5701df9fb39c7db143b4e4e29f968514d) |
| Independent reference and measured concurrency workload | [`098511c`](https://github.com/PhoebeK1m/smart-bean/commit/098511c6b2f0cb97fa903380f605080899974a4c) |
| Strategy experiments and saved hardware evidence | [`ce52439`](https://github.com/PhoebeK1m/smart-bean/commit/ce52439f265614d7a811d0ec39887ebf11f967fa); [diff](https://github.com/PhoebeK1m/smart-bean/compare/22b3d378b0c91ce11565efc73b2f4b0c2ea7ee82...ce52439f265614d7a811d0ec39887ebf11f967fa) |
| Interpreter comparison starting point | [`37e552f`](https://github.com/PhoebeK1m/smart-bean/commit/37e552f35794cb9e3f05e1e573f34f33f0d46f2e); already deterministic, no LLM removed |
| Frozen interpretation labels | [`545f44d`](https://github.com/PhoebeK1m/smart-bean/commit/545f44d7b8c61964487e8e385b07b1e984d989de) |
| Final parser, category handling and ordered plan adapter | [`2fac4e8`](https://github.com/PhoebeK1m/smart-bean/commit/2fac4e8ed149c0c334dd999de0a459509c083f4c); [diff](https://github.com/PhoebeK1m/smart-bean/compare/545f44d7b8c61964487e8e385b07b1e984d989de...2fac4e8ed149c0c334dd999de0a459509c083f4c) |
| Preserved parser measurements and correction patch | [`006a59f`](https://github.com/PhoebeK1m/smart-bean/commit/006a59f5fd7847da483b8694d635a5136c5d1b4c) |
| Application checkout inspected and regression-tested for this report | [`71fc658`](https://github.com/PhoebeK1m/smart-bean/commit/71fc658f543197b8ade559b24cf6a6e98c3bde91) |
| New reproduction evidence | [`9ac7ade`](https://github.com/PhoebeK1m/smart-bean/commit/9ac7adedaed3201fb5cb540270b96ed12a7ad3de); documentation/test tooling only |

There is **no single final evaluated commit for every measurement**. The final parser's seven recorded source hashes all match `2fac4e8`, also unchanged at inspected checkout `71fc658`. Its JSON `source_base_commit=37e552f` names HEAD while uncommitted development was being measured, not the final parser implementation. The concurrency stress/benchmark explicitly records `098511c`. The slower strategy profile's seven source hashes match `ce52439`. Two fast-profile files (`evaluation/strategies.py` and `evaluation/compare_strategies.py`) have no exact match among local commits. Keep that result labeled as a saved working-tree measurement with source hashes; do not claim an exact committed reproduction. Hardware records contain no backend revision or source hashes; `ce52439` stores the evidence but is not a verified running-hardware commit.

The two-rule patch reconstructs the v1 parser byte-for-byte against its recorded hash. Replacing the final quantified-category guard with the pre-compatibility guard likewise reproduces the first v2 parser hash. Neither is an invented historical commit. The v1 benchmark runner itself has no exact committed copy, so complete byte-identical reproduction of that original harness is unavailable.

## Decision 1 Offline interpretation

Keep the deterministic grammar with confirmation-only fuzzy suggestions. Implemented comparisons were the preserved interpreter adapter, keyword matching and grammar. Embeddings and LLMs were considered but **not benchmarked**. Embeddings were deferred because the parser met current pilot evaluation criteria, not because embeddings were shown inferior. The target Windows machine has not yet satisfied the deployment latency gate.

The change adds reusable scope/exclusion/compound rules, explicit device categories and an ordered plan adapter. Parsing and resolution remain independent of device I/O; fuzzy suggestions cannot authorize writes. The retained parser uses only the standard library and adds no model download or runtime dependency. [Decision report](https://github.com/PhoebeK1m/smart-bean/blob/006a59f5fd7847da483b8694d635a5136c5d1b4c/docs/command-interpretation-decision.md).

### Evaluation population and accuracy

Labels are agent-authored under user-approved policies, using a synthetic household. They were not derived from production outputs, but the same agent authored labels and implementation. **There is no independent blind external holdout.** “Reserved” describes the recorded development protocol, not a strong independence claim. Git commits preserve the labels and revision narrative; they alone cannot prove the author never saw reserved examples.

| Split | Cases | Role |
| --- | ---: | --- |
| Development | 52 | Used to build rules |
| Policy | 12 | Approved semantic cases |
| Original reserved H001–H020 | 20 | First v1 evaluation; became regression after failures were inspected |
| New reserved V001–V020 | 20 | Frozen before v2 corrections per the recorded protocol; first evaluated in the pre-compatibility v2 run |
| Combined total | 104 | Includes development and regression; not a generalization estimate |

Final comparison ([raw results](https://github.com/PhoebeK1m/smart-bean/blob/006a59f5fd7847da483b8694d635a5136c5d1b4c/evaluation/interpretation/results.json), `candidates.*.overall`; exact structured result includes refusal/clarification reasons):

| Approach | Correct /104 | Incorrect | Exact % | Supported execution | Unintended writes | Cases with unintended writes | Missing expected writes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| legacy | 14 | 90 | 13.461538461538462 | 6/61 | 7 | 5 | 206 |
| keyword | 9 | 95 | 8.653846153846153 | 7/61 | 0 | 0 | 229 |
| grammar | 104 | 0 | 100.0 | 61/61 | 0 | 0 | 0 |

“Unintended operations” counts stage/device writes whose target or value differs from the expected operation. The legacy seven writes occurred across five cases; this is not seven failed commands. All approaches recorded zero excluded writes, ambiguous-command executions and invalid acceptances on these cases; legacy also wrote seven times to devices designated untouched. Safe refusal with an unexpected reason still fails exact match. The grammar recorded zero missing, unintended, excluded or untouched-device writes.

### Accuracy by original category

Counts below are exact correct / category size, with percentages. Do not merge categories after seeing results; `basic` has only one case. Detailed split-specific category counts are also in graph 1's `approaches[].splits`.

| Category | Existing adapter | Keyword | Grammar |
| --- | --- | --- | --- |
| basic | 1/1 (100%) | 1/1 (100%) | 1/1 (100%) |
| room | 0/4 (0%) | 1/4 (25%) | 4/4 (100%) |
| toggle | 0/5 (0%) | 0/5 (0%) | 5/5 (100%) |
| category | 0/4 (0%) | 4/4 (100%) | 4/4 (100%) |
| exclusion | 0/21 (0%) | 0/21 (0%) | 21/21 (100%) |
| compound | 3/11 (27.2727%) | 0/11 (0%) | 11/11 (100%) |
| variation | 0/9 (0%) | 0/9 (0%) | 9/9 (100%) |
| negation | 0/4 (0%) | 0/4 (0%) | 4/4 (100%) |
| query | 2/4 (50%) | 0/4 (0%) | 4/4 (100%) |
| ambiguity | 2/4 (50%) | 1/4 (25%) | 4/4 (100%) |
| deduplication | 0/3 (0%) | 0/3 (0%) | 3/3 (100%) |
| invalid | 1/10 (10%) | 1/10 (10%) | 10/10 (100%) |
| multiple_rooms | 0/4 (0%) | 0/4 (0%) | 4/4 (100%) |
| device | 0/1 (0%) | 1/1 (100%) | 1/1 (100%) |
| legacy | 5/6 (83.3333%) | 0/6 (0%) | 6/6 (100%) |
| only | 0/3 (0%) | 0/3 (0%) | 3/3 (100%) |
| implicit | 0/3 (0%) | 0/3 (0%) | 3/3 (100%) |
| empty_scope | 0/2 (0%) | 0/2 (0%) | 2/2 (100%) |
| transcription | 0/4 (0%) | 0/4 (0%) | 4/4 (100%) |
| capability | 0/1 (0%) | 0/1 (0%) | 1/1 (100%) |

### Two original failures and corrections

H008 input, including punctuation: **“Kill every ceiling light apart from the bedroom one.”**

Expected (also the corrected result):
```json
{"kind":"execute","steps":[{"action":"off","device_ids":["kitchen_ceiling","living_ceiling"],"excluded_device_ids":["bedroom_ceiling"]}]}
```
Actual v1:
```json
{"kind":"clarification","reason":"ambiguous_target","candidate_device_ids":["bedroom_ceiling","kitchen_ceiling","living_ceiling"]}
```
Expected operations were `[{"kitchen_ceiling":false,"living_ceiling":false}]`; actual operations were `[]`. Exact-name lookup took priority over the explicit `every` quantifier. The correction resolves explicitly quantified categories first. Final compatibility handling excludes `device`/`devices` from that shortcut, preserving all-device capability filtering.

H013 input: **“Could you not switch off the porch light?”**

Expected/corrected: `{"kind":"reject","reason":"negated_request"}`.
Actual v1: `{"kind":"clarification","reason":"ambiguous_question"}`.
Both produced `[]` operations. Negation is now checked before generic question handling. This was a safe response-classification failure, not an accidental OFF command.

Sources: [frozen expected labels](https://github.com/PhoebeK1m/smart-bean/blob/545f44d7b8c61964487e8e385b07b1e984d989de/evaluation/interpretation/heldout.jsonl), [original predictions](https://github.com/PhoebeK1m/smart-bean/blob/006a59f5fd7847da483b8694d635a5136c5d1b4c/evaluation/interpretation/results-v1.json) (`candidates.grammar.cases.H008/H013`), [exact correction diff](https://github.com/PhoebeK1m/smart-bean/blob/006a59f5fd7847da483b8694d635a5136c5d1b4c/evaluation/interpretation/v1-to-v2.patch).


| Run and population | Exact | Supported execution | Interpretation |
| --- | ---: | ---: | --- |
| v1 original reserved | 18/20 (90%) | 9/10 | First exposure; two safe failures |
| v2 first run, old reserved | 20/20 (100%) | 10/10 | Corrected regression, not unseen |
| v2 first run, new reserved | 20/20 (100%) | 12/12 | New reserved population, same author |
| Final after compatibility fix, old/new reserved | 20/20 each | 10/10 and 12/12 | Repeat of exposed populations |
| Final combined | 104/104 (100%) | 61/61 | Development + policy + regression + reserved |

The subsequent non-switch compatibility regression arose in the existing suite, outside the 104-case corpus. All three result snapshots are retained; final reevaluation is not a third held-out evaluation.

### Parser resources and timing

macOS 15.6.1 ARM64, Python 3.12.4, development MacBook; exact CPU model/RAM were not recorded. Per approach: 100 development warmups, 30 randomized passes × 104 cases = **3,120 latency samples**, and **10 fresh processes** for startup/RSS. Seed: 20261130. P95 is nearest-rank (`ceil(0.95*n)-1` index). Samples measure normalization through resolved-plan construction on a prepared registry, excluding speech, HTTP, registry extraction, scheduling and physical control.

| Approach | Median ms | P95 ms | Load median ms | Load P95 ms | Median ready RSS increase bytes | MiB |
| --- | --- | --- | --- | --- | --- | --- |
| legacy | 0.016541 | 0.022167 | 68.13508350000001 | 97.674 | 13328384 | 12.7109375 |
| keyword | 0.002334 | 0.015791 | 11.275521000000001 | 12.361833 | 3112960 | 2.96875 |
| grammar | 0.041875 | 0.100792 | 11.5108335 | 15.09725 | 3194880 | 3.046875 |

Median sampled peak increases equal ready increases in this run. RSS includes fixture, registry and measurement overhead; samples every 5 ms can miss brief peaks. Model storage and added dependency bytes are recorded as zero for each implemented approach; this excludes already installed shared runtime dependencies. Recurring interpretation API cost is zero. CPU utilization, power consumption, total voice-stack memory and Windows performance were not measured. Python network entry points were blocked; an OS-level network-denied run could not start, so a physically disconnected deployment was not tested.

Graph 3 includes every final `latency_samples_ms` and `process_samples` value. Graph 4 also preserves historical timing samples; do not use different-run timings as evidence of algorithmic speedup.

## Decision 2 Concurrent device execution

Keep scheduler acceptance order for conflicting device sets and parallel work for disjoint sets. The complete read–modify–write and confirmation share device ownership with poll publication. A room reserves all selected members; all known online members ON means room toggle OFF, otherwise ON. Group writes can partially fail; they are not physical transactions. No global device I/O lock or automatic retry of uncertain toggles is claimed.

The later comparison tested production baseline behavior, stricter fresh reads, desired-state decisions, and coalescing windows of 0/25/50/100 ms. These are experiments, not production migrations. The experiment's “baseline” means the already-fixed manager, **not** the pre-project `bean-concurrency-baseline` tag. Desired mode saves reads but changes the meaning of a toggle after unobserved external changes. Coalescing implements a batch-final-state contract.

### Strategy measurements

Fast synthetic profile: read/write/confirmation delays **5/10/5 ms**, seven configurations × ten scenarios × three repetitions = **210 trials**, **2,877 accepted commands**, **1,305 applied simulated writes**. Slower synthetic profile: **50/200/50 ms**, seven configurations × three scenarios × one repetition = **21 trials**, **777 accepted commands**, **341 applied simulated writes**. All **231/231** final states matched the specified scenario result. Workloads used in-process ASGI HTTP, not real device transport.

For **100 toggles from OFF**, exact medians of three fast-profile runs:

| Strategy / window | Convergence median ms | Reads/run | Writes/run | Logical changes/run | Physical changes/run | Correct final states |
| --- | --- | --- | --- | --- | --- | --- |
| baseline / 0 ms | 2574.661957914941 | 200 | 100 | 100 | 100 | 3/3 |
| fresh / 0 ms | 2640.4629999306053 | 200 | 100 | 100 | 100 | 3/3 |
| desired / 0 ms | 1857.0085839601234 | 100 | 100 | 100 | 100 | 3/3 |
| coalesce / 0 ms | 40.21908389404416 | 2 | 0 | 100 | 0 | 3/3 |
| coalesce / 25 ms | 41.386457975022495 | 2 | 0 | 100 | 0 | 3/3 |
| coalesce / 50 ms | 64.94979199487716 | 2 | 0 | 100 | 0 | 3/3 |
| coalesce / 100 ms | 115.64145796000957 | 2 | 0 | 100 | 0 | 3/3 |

All finish OFF. Ordered baseline, fresh and desired execute all 100 physical toggles; the unspaced coalesced runs record all 100 logical actions but perform **zero** physical state changes. This is why preserving individual actions justifies retaining ordered execution. The coalesced convergence time is not an equivalent-work speedup.

For two toggles, ordered baseline/fresh/desired each make two writes and two state changes; coalescing makes zero writes and zero physical changes in these runs. The graph JSON includes target sequences, raw event/command timing, every trial and aggregate rows for all ten scenarios, including mixed operations and 10 ms-spaced requests. A write repeating an already-held value counts as an action but not a physical state change.

Graph 6 derives finite-workload throughput as `commands*1000/convergence_ms` and `writes*1000/convergence_ms`; those are labeled calculations, not measured sustainable throughput or capacity. Per-request ASGI round-trip raw samples were not saved, only their per-trial median/P95/max. Raw handler acceptance and command completion samples are present.

Sources: [full fast traces](https://github.com/PhoebeK1m/smart-bean/blob/ce52439f265614d7a811d0ec39887ebf11f967fa/evaluation/results/strategy-experiments/simulation-fast.json.gz), [full slower traces](https://github.com/PhoebeK1m/smart-bean/blob/ce52439f265614d7a811d0ec39887ebf11f967fa/evaluation/results/strategy-experiments/simulation-demo.json.gz), [strategy contracts and interpretation](https://github.com/PhoebeK1m/smart-bean/blob/ce52439f265614d7a811d0ec39887ebf11f967fa/docs/strategy-experiments.md).


### Independent and overlapping device work

At `098511c`, eight simulated devices across four rooms ran **1,000 seeded bursts × 100 commands = 100,000 accepted commands**, with concurrent polling and mixed individual, room and overlapping groups. The independent sequential reference matched physical/cache final states, outcomes and per-device write order exactly; **266,865 simulated writes**, zero lost commands, duplicate writes or observed deadlocks. Seeds: **20261130–20262129**. Total workload time **48.98622266703751 seconds**, maximum simulated delay 0.0002 seconds; not a realistic LAN throughput workload.

Separate two-device benchmark: each write has a configured **200 ms** delay and immediate confirmation reads. Nine samples per mode, milliseconds:

| Repetition | Serial ms | Concurrent ms |
| --- | --- | --- |
| 1 | 404.62729206774384 | 204.47233400773257 |
| 2 | 407.54379192367196 | 202.23562500905246 |
| 3 | 407.1474999655038 | 204.67725000344217 |
| 4 | 404.08045798540115 | 205.77358303125948 |
| 5 | 408.6798339849338 | 205.2379579981789 |
| 6 | 410.588665981777 | 205.39154100697488 |
| 7 | 412.4506670050323 | 205.62008291017264 |
| 8 | 407.80920803081244 | 206.70595800038427 |
| 9 | 409.22499995213 | 202.3717500269413 |

Medians: **407.80920803081244 ms serial**, **205.2379579981789 ms concurrent**; the agreed ≤300 ms concurrent median passed. Original Bean already overlapped independent devices: this comparison establishes retained parallelism against a deliberately serial baseline. [raw benchmark and stress record](https://github.com/PhoebeK1m/smart-bean/blob/0780ca13a34f6f70f2fecb492f9b86c8f79e5b62/evaluation/results/concurrency.json).


[Event-gated independent test](https://github.com/PhoebeK1m/smart-bean/blob/f824d2b06635dd0f963c8b177c74ca31c004e6b1/tests/test_concurrency.py#L172) requires both device writes to enter before either may finish. [overlapping group and individual test](https://github.com/PhoebeK1m/smart-bean/blob/098511c6b2f0cb97fa903380f605080899974a4c/tests/test_scheduler.py#L14) accepts three overlapping operations: ON(a,b,c,d), OFF(d), then OFF(a,b). It holds the first operation behind an Event, verifies the later OFF(d) has not started, and checks all three complete with cache {a: OFF, b: OFF, c: ON, d: OFF}. This test passed in the new full-suite run. Stress checks independently compare each conflicting device's writes. Browser records additionally report `room_device_order=true` and `independent_device_concurrency=true`; those booleans are not measured overlap durations.


### Both hardware trials in full

One real Tuya device, generic ID `light`, initially ON. Each trial issued OFF, ON, then two concurrently submitted toggles. All eight recorded commands completed; each trial finished ON with `restored=true`. The server chose toggle order. No experimental strategy was deployed between trials.

Every command's `accepted_at`, `started_at`, `finished_at`, `completion_ms` and `execution_ms` is **null**. Only client durations are recorded. “Acceptance” below means POST receipt round trip. “Completion” means elapsed time from that command's own client submission until its completed record was observed, including HTTP/status polling at 25 ms intervals. Do not subtract these to invent device execution time or queue delay, or concatenate the commands into a measured shared timeline.

| Trial | Sequence | Action | Receipt round trip ms | Observed completion ms | Execution start | Reported state |
| --- | --- | --- | --- | --- | --- | --- |
| first | 9 | off | 2.262249938212335 | 359.9074579542503 | not recorded | OFF |
| first | 10 | on | 2.5357920676469803 | 311.8447500746697 | not recorded | ON |
| first | 11 | toggle | 1.9468340324237943 | 2161.1858339747414 | not recorded | OFF |
| first | 12 | toggle | 3.2348750391975045 | 2705.5130840744823 | not recorded | ON |
| repeat | 13 | off | 2.3710839450359344 | 332.4365000007674 | not recorded | OFF |
| repeat | 14 | on | 1.2137079611420631 | 308.73458296991885 | not recorded | ON |
| repeat | 15 | toggle | 2.0669159712269902 | 370.635790983215 | not recorded | OFF |
| repeat | 16 | toggle | 3.4264579880982637 | 761.351624969393 | not recorded | ON |

First trial, five device-check round trips (ms): `198.28250003047287, 59.866499970667064, 61.602249974384904, 40.50983290653676, 57.90450004860759`.


Repeat trial, five device-check round trips (ms): `101.89825005363673, 50.28941703494638, 36.616207915358245, 48.273166990838945, 51.79399996995926`.


Sources: [first trial](https://github.com/PhoebeK1m/smart-bean/blob/ce52439f265614d7a811d0ec39887ebf11f967fa/evaluation/results/strategy-experiments/hardware-first.json) and [repeat trial](https://github.com/PhoebeK1m/smart-bean/blob/ce52439f265614d7a811d0ec39887ebf11f967fa/evaluation/results/strategy-experiments/hardware-repeat.json); all original numbers are copied without rounding into graph 5. The repeat additionally records `unresolved_before_restoration=false`; that field is absent from the first file, not inferred false. First-trial setup hit an older response schema after OFF and restored ON; those two setup/recovery commands are disclosed in the existing report but were not timed in the saved trial.

The measurements show quick receipts and slower, variable completion while preserving both toggles. They cannot identify why the first pair was slower, separate native retries/transport/lock waits, count actual wire writes, establish independent-device hardware concurrency, or estimate reliability/tail latency from two trials. Hardware backend revision, exact host specification and device model were not saved. UTC JSON dates are December 1; the local America/Chicago trials occurred November 30.

## Debugging story Stale polling publication

The frozen regression is [test_poll_batch_cannot_overwrite_completed_command](https://github.com/PhoebeK1m/smart-bean/blob/f824d2b06635dd0f963c8b177c74ca31c004e6b1/tests/test_concurrency.py#L66). Event sequence:

| Event | Original behavior | Fixed behavior |
| --- | --- | --- |
| 0 | Device A OFF; cache OFF | Device A OFF; cache OFF |
| 1 | Poll A captures OFF; poll B is held by an Event; A publication waits for batch | A read/publication occurs within A ownership; only B remains held |
| 2 | Command A ON completes and confirms; device/cache both ON | Command A ON completes after A poll ownership; device/cache both ON |
| 3 | Release B; batch publishes old A OFF; device ON/cache OFF | Release B; B publishes its result; device/cache A remain ON |

Expected final state is physical **ON**, cache **ON**. Actual original state is physical **ON**, cache **OFF**. Actual fixed state is **ON/ON**. The new observational probe records these boundaries in [verification JSON](https://github.com/PhoebeK1m/smart-bean/blob/9ac7adedaed3201fb5cb540270b96ed12a7ad3de/evaluation/results/submission-verification.json) (`historical[].poll_probe`). Event positions are ordinal; there are no measured race-timeline milliseconds.

The root cause is the original `refresh_all` gathering observations and publishing them after all reads completed, outside each device's command ownership. The fix publishes each observation under its device lock; unrelated slow devices no longer delay its publication past a later command.

Alternative explanations excluded **by this controlled reproduction**, not invented historical debugging steps:

| Alternative explanation | Observation excluding it in this test |
| --- | --- |
| ON command was lost or failed | Awaited command returns confirmed ON; simulated physical state is ON after polling |
| Device itself reverted OFF | Physical state stays ON while cache alone becomes OFF |
| Another OFF request won | The controlled test issues one ON and no OFF command |
| Browser rendering or LLM interpretation caused the symptom | Test calls the manager directly; neither subsystem participates |
| A guessed sleep happened to trigger the result | Events force capture, blocked B, completed ON and release; timeout is only a failure guard |

This test does not rule out separate real-device/network/external-controller faults. Those are absent from the simulation.

The identical test-file hash is recorded in verification. At [`f824d2b`](https://github.com/PhoebeK1m/smart-bean/commit/f824d2b06635dd0f963c8b177c74ca31c004e6b1): **4 passed, 6 failed**. At [`e710e0a`](https://github.com/PhoebeK1m/smart-bean/commit/e710e0a5701df9fb39c7db143b4e4e29f968514d): **10 passed, 0 failed**. The single stale-poll test changes from **0/1 to 1/1**. **The 4/10 → 10/10 improvement is not the polling fix alone**: that commit also fixes two room-toggle cases, assistant confirmation, initial add observation and replacement-device binding; the individual toggle and independent-overlap controls already passed. The fix also addresses browser snapshot ordering separately. Expected results in the original ten-test file are unchanged.

## What remains Voice interaction lifecycle

Against inspected checkout `71fc658`, a second “Hey Bean” cannot start a new interaction while the first is recording, transcribing or awaiting its assistant/device result in that browser.

- [sendAssistantMessage](https://github.com/PhoebeK1m/smart-bean/blob/2fac4e8ed149c0c334dd999de0a459509c083f4c/app/static/js/app.js#L1316) sets `assistantBusy` before the request and clears it in `finally`; it awaits the assistant result and speech setup.
- [initAssistant canListen/canRecord](https://github.com/PhoebeK1m/smart-bean/blob/2fac4e8ed149c0c334dd999de0a459509c083f4c/app/static/js/app.js#L1375) gates listening on `!assistantBusy`, voice busy/recording/controller state and overlay state. `canRecord` also rejects while assistant work is busy.
- [BeanVoice.start/finish](https://github.com/PhoebeK1m/smart-bean/blob/63ec25d6de868e50bcc61d10139b21e1076d74c5/app/static/js/voice.js#L204) keeps voice busy during recording/transcription; `finish` then awaits `onTranscript`, which calls `sendAssistantMessage`.
- [BeanWake.tick/pause/start](https://github.com/PhoebeK1m/smart-bean/blob/43fe49225de5cf9a0d97b57d6cb302bcc2ba52eb/app/static/js/wake.js#L86) pauses/releases capture when `canListen` is false; a wake event rechecks the guard before calling `onWake`. Ignored wake events are not accepted scheduler commands.
- [wake websocket](https://github.com/PhoebeK1m/smart-bean/blob/43fe49225de5cf9a0d97b57d6cb302bcc2ba52eb/app/routers/wake.py#L25) holds `_wake_lock` for one recognizer connection, rejects another with 1013, and cleans up its subprocess. This is not a complete recording/transcription/submission ownership protocol.

Existing voice/UI tests exercise mocked cleanup, duplicate/stale callbacks and failures; scheduler tests exercise structured-command ordering, cancellation and independent progress. Neither establishes end-to-end acceptance of repeated spoken requests while earlier device work runs, microphone exclusivity across the whole lifecycle, or resistance to speaker feedback on real hardware.

Future work remains an explicit voice-session lifecycle: `LISTENING → RECORDING → TRANSCRIBING → SUBMITTING → LISTENING`. Re-arm after scheduler acceptance when audio coordination permits; retain one microphone owner and distinguish ignored wake events from accepted submissions. Force delayed transcription/device work, repeated detections, worker cancellation/restart, transcription failures and playback. Assert ≤1 recording session and one accounted execution per accepted submission, then test with a real microphone/speaker. **No voice-lifecycle change is included here.**


## Reproduction commands

From a local checkout containing the listed commits; outputs below go to `/tmp` so saved evidence is not overwritten. New timing values will vary. These commands do not push. Run hardware commands only when intentionally demonstrating the selected physical device.

```sh
uv sync --locked
uv run --no-project python evaluation/interpretation/validate.py
uv run --locked python scripts/build_submission_evidence.py --check
uv run --locked python scripts/verify_submission_evidence.py --output /tmp/bean-submission-verification.json
# Original baseline archive with the frozen regression file:
uv run --locked python scripts/reproduce_concurrency_baseline.py
# Focused current regression and voice tests:
BEAN_TEST_TUYA_HARDWARE=0 uv run --locked pytest -q tests/test_concurrency.py tests/test_scheduler.py tests/test_reference.py tests/test_strategies.py tests/test_interpretation.py tests/test_wake.py tests/test_voice.py -m 'not network'
node --test tests/test_wake_ui.cjs tests/test_voice_ui.cjs tests/test_device_state_ui.cjs
```

For evaluations at the measured committed sources, create disposable archives without changing the active branch (each block runs independently):

```sh
# Final parser: all measured source hashes match 2fac4e8.
parser_snapshot=$(mktemp -d /tmp/bean-parser.XXXXXX)
git archive 2fac4e8 | tar -x -C "$parser_snapshot"
uv run --directory "$parser_snapshot" --locked python -m evaluation.interpretation.run --passes 30 --startup-runs 10 --seed 20261130 --output /tmp/bean-parser-results.json

# Independent reference/stress and nine serial/concurrent samples.
concurrency_snapshot=$(mktemp -d /tmp/bean-concurrency.XXXXXX)
git archive 098511c | tar -x -C "$concurrency_snapshot"
uv run --directory "$concurrency_snapshot" --locked python -m evaluation.run --repetitions 1000 --burst 100 --seed 20261130 --max-delay 0.0002 --benchmark 9 --output /tmp/bean-concurrency-results.json

# Strategy implementation: exact match for the slower profile.
strategy_snapshot=$(mktemp -d /tmp/bean-strategies.XXXXXX)
git archive ce52439 | tar -x -C "$strategy_snapshot"
uv run --directory "$strategy_snapshot" --locked python -m evaluation.compare_strategies --read-ms 50 --write-ms 200 --confirm-ms 50 --repetitions 1 --scenario single_toggle --scenario hundred_toggles --scenario ten_toggles_spaced_10ms --output /tmp/bean-strategy-demo.json
# Same fast workload on committed code; not byte-identical to the original fast working tree.
uv run --directory "$strategy_snapshot" --locked python -m evaluation.compare_strategies --read-ms 5 --write-ms 10 --confirm-ms 5 --repetitions 3 --output /tmp/bean-strategy-fast.json
```

Recover and check the original parser failures without pretending the old runner source is preserved:

```sh
historical_parser=$(mktemp -d /tmp/bean-parser-v1.XXXXXX)
git archive 006a59f | tar -x -C "$historical_parser"
(cd "$historical_parser" && patch -R -p1 < evaluation/interpretation/v1-to-v2.patch)
(cd "$historical_parser" && uv run --locked python - <<'CHECK_V1'
import hashlib, json
from pathlib import Path
from evaluation.interpretation.run import load
saved = json.loads(Path('evaluation/interpretation/results-v1.json').read_text())
p = Path('app/assistant/interpretation.py')
assert hashlib.sha256(p.read_bytes()).hexdigest() == saved['source_sha256'][str(p)]
interpret, registry = load('grammar')
for case in map(json.loads, Path('evaluation/interpretation/heldout.jsonl').read_text().splitlines()):
    if case['id'] in {'H008', 'H013'}:
        actual = interpret(case['input'], registry).as_dict()
        assert actual == saved['candidates']['grammar']['cases'][case['id']]['actual']
        print(case['id'], 'expected:', case['expected'], 'actual:', actual)
CHECK_V1
)
```

Interactive simulated comparison and browser check (two terminals; installed Chrome path shown for the measured Mac environment):

```sh
uv run --locked uvicorn evaluation.demo:app --host 127.0.0.1 --port 8012
# Open http://127.0.0.1:8012/experiments.html?client=A and Open Window B.
uv run --no-project --with playwright==1.65.2 python scripts/check_strategy_demo.py --url http://127.0.0.1:8012 --browser '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' --output /tmp/bean-strategy-browser.json
```

Normal hardware backend must already be configured/running with its encrypted secrets; the harness consumes no keys itself. These commands create a **new** hardware trial, not an exact reconstruction of the unrecorded old backend revision:

```sh
# Read-only checks:
uv run --locked python -m evaluation.measure_hardware --device light --url http://127.0.0.1:8000 --reads 5 --output /tmp/bean-hardware-reads.json
# Intentionally switches the selected light, then checks restoration:
uv run --locked python -m evaluation.measure_hardware --device light --allow-switch --url http://127.0.0.1:8000 --reads 5 --output /tmp/bean-hardware-switching.json
```

Current full regression command: `BEAN_TEST_TUYA_HARDWARE=0 uv run --locked pytest -q -m 'not network'`; JavaScript: `node --test tests/*.cjs`. The new verification ran 691 Python passes, one hardware skip (network tests excluded), and 66 JavaScript passes. These are regression counts at the inspected checkout, not reruns of the historical performance workloads.

## Graph recommendations and captions

For slide 3, use **correct/incorrect stacked bars** for the three approaches on 104 cases, with a visibly separate 20-case reserved panel. Caption: “Exact structured-result matches on 104 synthetic cases: grammar 104, legacy 14, keyword 9. The combined corpus includes development and regression data; grammar first matched 20/20 newly reserved cases.” Include denominators; no “100% natural-language accuracy” headline. Category and latency charts belong in the appendix, since refusal reasons and tiny categories need explanation.

For slide 4, prioritize **the two hardware toggle pairs**, one small panel per trial, with receipt/completion markers relative to each request's own submission and reported OFF → ON states. Mark execution start “unrecorded.” Caption: “Both concurrent toggle pairs completed and restored ON; receipt round trips were 1.95–3.43 ms while completion varied substantially.” Pair it with **physical transition counts for two simulated toggles**: ordered = 2, coalesced = 0, both final OFF. This explains the chosen action-preservation contract. A small nine-sample serial/concurrent dot plot may replace the timing panel if space is tight; it proves independent-device concurrency only in simulation.

For slide 5, use **two ordinal event lanes**, before/after the poll fix, highlighting physical ON/cache OFF versus ON/ON. Caption: “A delayed batch published stale OFF after a confirmed ON; per-device read/publication ownership keeps the newer state.” Add the single poll regression **0/1 → 1/1**. If showing **4/10 → 10/10**, explicitly label it “combined concurrency fixes,” not “polling fix.” Do not invent millisecond spacing.

The nine JSON graph sections each contain source paths/fields, units, sample sizes, commit/environment provenance, takeaways and caveats. Full floating-point samples are retained; report tables round only category percentages for readability. Avoid a giant coalescing “speedup” bar without action counts, a connected learning curve across different reserved datasets, or hardware execution-duration bars from null timestamps.


## Submission checks and remaining gaps

- The [README scope-change explanation](https://github.com/PhoebeK1m/smart-bean/blob/006a59f5fd7847da483b8694d635a5136c5d1b4c/README.md#L11) explicitly names the Interactive GPU Particle Physics Sandbox proposal and the transition to existing Bean. Starting work is distinguished from new contributions.
- [Contribution statement](https://github.com/PhoebeK1m/smart-bean/blob/006a59f5fd7847da483b8694d635a5136c5d1b4c/README.md#L148): Phoebe developed the existing application and owns scope/architectural decisions; Codex assisted investigation, implementation, tests, reference/evaluation tooling and documentation. Labels are agent-authored under approved policies, not independently human-annotated.
- All 32 source files in the JSON manifest were verified tracked and byte-identical to their pinned commits. All raw strategy-bundle SHA-256 and decompressed checksums matched. The new deliverables are committed separately; no source results were rewritten.
- Links in these revised documents use full commit-pinned GitHub URLs. Local `origin/main` records `71fc658f543197b8ade559b24cf6a6e98c3bde91`; a fresh remote read was unavailable, so live accessibility was not verified. The two new evidence commits remain local unless the user later publishes them. No remote push was performed.
- Selected numerical evidence was inspected for credential-valued fields, private-key material, private IPs and email addresses, including decompressed traces. None were found in numerical evidence. One private IP pattern appears in the README's illustrative configuration next to `YOUR_TUYA_DEVICE_ID`; it was not copied into the deliverables. Hardware files use generic `light` and contain no device key, vendor ID, IP or household configuration. Interpretation/strategy household fixtures are documented synthetic. This is a scoped evidence check, **not a complete repository/history secret audit**.
- Missing evidence: blind external language labels; embedding/LLM comparison; measured target Windows resources; hardware execution-start timestamps/backend revision/model; multi-device hardware concurrency; exact committed fast-profile/v1-runner sources; sustained capacity/tail-latency testing; real-microphone repeated voice sessions. Do not upgrade these to established claims.
- The older six-slide PDF predates the parser/hardware evidence. This task supplies revised slide text, not a newly rendered PDF; assemble and inspect the final PDF before submission.
