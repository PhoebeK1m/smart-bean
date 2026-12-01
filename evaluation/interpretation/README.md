# Offline interpretation evaluation fixtures

Frozen evaluation inputs for [Decision 1](../../docs/command-interpretation-decision.md).
The user approved policies S1–S9 before implementation. Labels were authored
without production-parser outputs; policy approval is not a claim of independent
human annotation or blind evaluation.

| File | Purpose |
| --- | --- |
| `registry.json` | User-proposed synthetic household: 4 rooms, 11 devices, 9 lights, one fan and one smart plug; mixed, all-ON, and all-OFF initial states |
| `development.jsonl` | 52 labeled cases for grammar development and safety regressions |
| `heldout.jsonl` | First 20 reserved cases; now regression data after two safe v1 failures |
| `heldout_v2.jsonl` | 20 fresh reserved cases, labeled and frozen before the v2 correction |
| `policy.jsonl` | 12 cases exercising the approved semantic choices |
| `validate.py` | Standard-library fixture integrity checker; no production imports |
| `manifest.json` | Frozen corpus hashes and approval/revision provenance |
| `baselines.py` | Keyword baseline and original-parser scope adapter |
| `reference.py` | Boolean simulator with no production imports |
| `run.py` | Accuracy, operation, latency, startup and RSS measurement harness |
| `results-v1.json` / `results.json` | Original and final measurements with raw samples and source hashes |
| `results-v2-before-compatibility-fix.json` | First evaluation of the fresh v2 split, before a legacy regression exposed global-device capability filtering |
| `v1-to-v2.patch` | Correction diff; reversing it recovers the recorded v1 grammar source |

The pool is the user's 101 candidate commands plus the original request and
existing assistant examples. The registry follows the supplied household:
Desk Lamp, Bedside Lamp, Ceiling Light and Fan in Bedroom; Floor Lamp, TV Backlight
and Ceiling Light in Living Room; Ceiling Light, Counter Light and Smart Plug in
Kitchen; Porch Light on the porch. Names such as “porch lamp” may be adapted to
“porch light.” There is no garage, upstairs, lock, brightness capability, or
conversation memory. Optional brightness examples check rejection only; dialogue
follow-ups are deferred. A declined command is still an evaluation case.

Each line is one self-contained case with shared fixture references:

- `registry` selects `registry_id` in `registry.json`; `initial_state` selects a
  complete boolean map there. Every synthetic device is online.
- `expected` is the canonical resolved structured result. `execute.steps` is an
  ordered list; each step names its action, exact targets, exclusions, and toggle
  mode where applicable. Queries cannot contain executable steps.
- `expected_operations` is an ordered list of explicit device-to-boolean write
  maps, one map per stage. Map order is immaterial; stage order matters. Even an
  ON write to an already-ON light counts as a write. Repeated toggle stages must
  remain present.
- `expected_unchanged` means **never written** during the whole request. It is
  not the set whose final value happens to equal its initial value. Exclusions
  are also checked per stage: an explicit later action may target a previously
  excluded device.
- `policy_dependencies` points to approved decision IDs; `approved_policy`
  records the semantic contract used by the labels.
- `supported_unambiguous` predeclares cases expected to execute under the
  proposed contract. Report its execution exact-match rate separately from the
  overall result rate and clarification/coverage rates. Typos requiring a
  correction confirmation do not count as one-turn execution successes.

Labels were manually specified from English requirements and registry membership.
Formatting helpers expanded literal IDs and booleans and computed untouched-set
complements; they did not parse English or call production code. The checker
validates internal consistency, including toggle transitions; it cannot validate
the intended meaning of a sentence. Since the same agent authored both design
and labels, these splits are reserved, not blind external evaluation. Initial
labels were frozen before implementation. The first reserved run scored 18/20,
with two safe failures (H008 quantified ceiling lights, H013 a negated question).
Those labels/results were preserved; 20 new labels were frozen before correcting
the rules. The revised parser scored 20/20 on the fresh split. A subsequent
existing-suite failure required preserving the old global-device filtering of
non-switches; final reevaluation retained 104/104. This repeat is not a second
fresh evaluation. Label changes require rationale/versioning, never a rewrite
to fit implementation.

Development cases D006/D007 explicitly preserve an excluded desk lamp that
starts ON/OFF respectively; D051 checks preservation during an OFF command.
D052 requires an explicit OFF after an ON stage, which is different from an
exclusion. D019 must show two toggle writes despite an unchanged final state.
D028/D030 cover ambiguity; D029/D047 ensure unresolved targets prevent all writes.
Policy P004 addresses a wholly outside-scope exclusion; P005/P006 are
empty-selection no-ops. P007/P008 require confirmation of fuzzy corrections.

Run the fixture check without installing parser or model dependencies:

```sh
UV_CACHE_DIR=/private/tmp/bean-decision1-uv-cache \
  uv run --no-project python evaluation/interpretation/validate.py
```

On Windows, omit the macOS-specific cache environment assignment and run
`uv run --no-project python evaluation/interpretation/validate.py`.
The checker verifies all **104 records** and their frozen hashes without changing
labels. It is not an accuracy benchmark.
The measurement protocol, acceptance proposals,
baseline design, and scheduler boundary are in the Decision 1 document.

Before implementation, existing behavior was checked at `37e552f` on the development Mac with:

```sh
UV_CACHE_DIR=/private/tmp/bean-decision1-uv-cache BEAN_TEST_TUYA_HARDWARE=0 \
  uv run --locked --no-sync pytest -q tests/test_assistant.py \
  tests/test_assistant_schedule.py tests/test_live_demo.py -m 'not network'
```

Observed preparation result: **125 passed in 5.09 seconds**. Current comparison
and full regression results are recorded in the Decision 1 report.
No physical-device operations or paid API calls were used in this evaluation.
