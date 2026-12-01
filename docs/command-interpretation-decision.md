# Decision 1 Offline command interpretation

Accepted after user approval of S1–S9: a compositional deterministic parser with
confirmation-only fuzzy suggestions. The revised parser matched all 104 labeled
cases, including 20 fresh reserved cases, with no unintended operations. On the
development MacBook, median interpretation time was 0.042 ms and p95 was 0.101 ms.
These are small-corpus development measurements, not Windows deployment or
general natural-language accuracy claims.

## Choice

The inspected baseline, `37e552f35794cb9e3f05e1e573f34f33f0d46f2e`, already used
local deterministic command matching. There was no LLM dependency to remove or
recorded LLM comparison dataset. The actual gaps were composition and scope:
“lights” included fans/plugs because only switch capability and transport type
were recorded.

| Alternative | Work performed | Decision |
| --- | --- | --- |
| Existing interpreter | Preserved parser plus adapter reproducing its original exact lookup and all-switch light semantics | Historical comparison; seven unintended operations on the new corpus |
| A Keyword matching | One explicit power action, exact names and simple category/room scopes; extra qualifiers refused | Implemented; too little command coverage |
| B Grammar and fuzzy suggestions | Reusable regex clauses, typed selectors, deterministic resolution, bounded similarity suggestions | Accepted; no new dependencies or model weights |
| Lark or RapidFuzz within B | Considered, not installed | No demonstrated need to replace the small grammar or confirmation-only matcher |
| C Grammar and local embeddings | Considered, not benchmarked or installed | Deferred; no observed headroom on the revised reserved set for the approved +5 percentage-point gate; broader inputs might change that conclusion |
| D LLM | Considered, unbenchmarked; no recorded outputs or paid calls | Not adopted for the demonstrated command domain |

The implementation uses [`re`](https://docs.python.org/3/library/re.html) for
grammar components and [`difflib.SequenceMatcher`](https://docs.python.org/3/library/difflib.html)
for complete entity-string comparisons. Suggestions require ≥0.75 for rooms or
≥0.80 for device references and a 0.08 margin over a different candidate set.
Scores are not probabilities. Fuzzy matching cannot authorize writes or rewrite
action polarity, negation, logical operators or parameters.

[Lark](https://github.com/lark-parser/lark) offers a formal EBNF parser and
[RapidFuzz](https://github.com/rapidfuzz/RapidFuzz) offers optimized string metrics.
[all-MiniLM-L6-v2](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2)
and [FastEmbed](https://github.com/qdrant/fastembed) remain candidates for an
optional semantic experiment; FastEmbed is a runtime, not a separate model.
Such an experiment must pin weights/tokenizer/runtime, use a small in-memory
canonical-intent matrix, and preserve deterministic scope/exclusion/ordering
validation. No embedding resource or latency comparison is claimed here.

## Change

Local commits: `545f44d` freezes the labeled inputs and `2fac4e8` implements the
interpreter, category editor, plan adapter and evaluation harness. They have not
been pushed. Inspect their diffs with:

```sh
git show 545f44d
git show 2fac4e8
git diff 37e552f..2fac4e8 -- app tests evaluation/interpretation
```

Measurements were taken before these commits; their source SHA-256 records identify
the measured file contents, which were committed unchanged.

The path is typed input or local transcription → normalization → grammar →
typed intents → registry resolution → ordered plan → application-owned plan
runner → existing concurrent scheduler. Time, location, weather, calendar,
schedule, free-time and device-list tools retain their allowlisted handlers.

[`interpretation.py`](../app/assistant/interpretation.py) imports only the standard
library. Immutable `Device`, `Selector`, `Intent`, `Step`, and `Result` values
separate language parsing from registry resolution. Neither `parse` nor `resolve`
reads device state, accesses a network, invokes speech, or submits commands.

An intent has an action, selector union, exclusion union and bounded repeat
count. Selectors represent devices, rooms, categories/subtypes, or all switches.
A result is `execute`, `query`, `clarification`, `reject`, or `noop`. Executable
steps contain an action, sorted unique target IDs, protected exclusion IDs and,
for toggles, a group/individual mode. Example:

```json
{
  "kind": "execute",
  "steps": [
    {"action": "toggle", "device_ids": ["desk_lamp"], "excluded_device_ids": [], "toggle_mode": "individual"},
    {"action": "toggle", "device_ids": ["desk_lamp"], "excluded_device_ids": [], "toggle_mode": "individual"}
  ]
}
```

The grammar composes action aliases, polite wrappers, target-before-state forms,
room/category unions, exclusions, connectors and repeats. “But turn off” starts
an action; “but the bedroom” subtracts a scope. “The kitchen one” inherits a
category/subtype. Exact multiword names are checked before splitting target
coordination; ambiguous name/room/category collisions clarify. Unknown qualifiers
fail safely. These are reusable rules, not complete-sentence lookup tables.

All clauses resolve before any device work is accepted. Unknown or ambiguous
exclusions invalidate the request. Exclusion means no writes in that stage,
regardless of starting power; a later explicit action can target that device.
Deduplication occurs within a step, never across repeated steps. A pronoun needs
one unique device antecedent within the same input; no conversation memory exists.

The device API/editor now exposes category (`light`, `fan`, `plug`, `other`) and
optional light subtype (`lamp`, `ceiling`, `strip`, `wall`). Relevant unclassified
devices or unspecified required subtypes trigger clarification. Names do not
determine category. Existing devices remain controllable by explicit name/ID or
all-device scopes. Only synthetic demo/example configs were classified; household
configuration was not changed.

[`plans.py`](../app/devices/plans.py) owns accepted work independently of the HTTP
request. The first child is accepted synchronously to preserve scheduler ordering.
Each later stage waits for its predecessor, even with disjoint targets; devices
inside a stage may overlap. Failure, uncertainty or cancellation stops later
stages. Metadata/object bindings are checked before each stage and again under
device locks. Other clients can interleave between stages: this is not a
transaction or whole-plan reservation. No automatic retries or rollback occur.

Plans have at most 16 steps, 256 outstanding plans by default, and 1,024 retained
records. Shutdown cancels/drains owned plans before closing the scheduler. Status
and cancellation use `GET` / `DELETE /api/commands/plans/{plan_id}`. Single-stage
responses retain existing command IDs and device/group data, adding a plan ID;
multi-stage responses report completed stages. Accepted work survives a caller
timeout/disconnect, but in-memory history does not survive server restart.
This execution adapter belongs to Decision 2; pure interpretation tests remain
independent of it.

| Policy | Approved behavior |
| --- | --- |
| S1 Only | Clarify; never infer opposite-state writes to other devices |
| S2 Implicit requests | Reject; explicit polite requests are allowed; questions/prohibitions never become power actions |
| S3 Exclusions | Clarify unknown or wholly outside-scope selectors; fully excluded selections are reported no-ops |
| S4 Compounds | Written order, complete validation first, stop on failure; clarify incomplete “on and off” binding |
| S5 Toggles | Group: all selected online members ON → OFF, otherwise ON; individual: invert; preserve repeats |
| S6 Typos | Suggest and require confirmation; never auto-execute fuzzy matches |
| S7 Categories | Explicit metadata; lights exclude fans/plugs; clarify unclassified relevant devices |
| S8 Brightness | No brightness writes; reject unsupported dimming and invalid ranges |
| S9 Gates | ≥95% supported-unambiguous exact match; 100% on enumerated resolver tests; zero unsafe/excluded writes; offline; no API cost; median <10 ms on target hardware; embeddings need ≥5 points improvement and an approved resource budget |

Legacy room/all-light tests were corrected under S7 to assert untouched fans and
plugs while retaining exact-room and confirmation checks. The offline fan-failure
test now explicitly targets room devices. Demo fixtures received light categories.
A former chained-command rejection was superseded by ordered-plan tests under S4.
Frozen evaluation expectations were not changed to match implementation.

## Check

### Labels and first-iteration failures

The [fixtures](../evaluation/interpretation/README.md) use the supplied four-room,
11-device household: nine lights, one fan and one plug. Literal labels specify
structured results, ordered writes, untouched devices, and complete initial-state
references. Exclusions are tested with the excluded device ON and OFF. Labels
were authored without production-parser output and frozen with
[SHA-256 hashes](../evaluation/interpretation/manifest.json). They are agent-authored
under user-approved policies, not blind external or independently human-annotated
ground truth.

The first 84 cases comprised 52 development, 12 policy and 20 reserved cases.
The first grammar passed development/policy but scored **18/20 reserved**, with
**9/10 supported execution** and zero unintended writes:

- H008: “Kill every ceiling light apart from the bedroom one” incorrectly asked
  which ceiling light; exact-name matching overrode the explicit `every` quantifier.
- H013: “Could you not switch off the porch light?” produced a generic question
  clarification instead of the labeled prohibition rejection. It also wrote nothing.

[First-run results](../evaluation/interpretation/results-v1.json) and the
[two-rule correction diff](../evaluation/interpretation/v1-to-v2.patch) are preserved.
Reversing that patch reconstructs the first grammar source; its SHA-256 was checked
against the first-run artifact. The original reserved set became regression data
after its failures were inspected. Twenty additional cases were manually labeled
and frozen before the revision. The revised grammar scored **20/20** on those fresh
cases, including **12/12 supported execution**, and **104/104** overall. The overall
score includes development/regression data and is not a generalization estimate.

The final existing-suite pass then exposed a related compatibility regression:
the new quantifier rule must preserve `all devices` filtering out non-switches.
That rule was corrected using the existing regression, without changing any
labels. The [first v2 measurements](../evaluation/interpretation/results-v2-before-compatibility-fix.json)
are retained. Final reevaluation remained 104/104, including 20/20 on the second
reserved set; that repeat is not another fresh evaluation.

### Measurements

[Revised results](../evaluation/interpretation/results.json) were measured on macOS
15.6.1 ARM64 / Python 3.12.4. Every implemented approach received the same cases,
100 development warmups, 30 seeded randomized timed passes, and ten fresh processes
for startup/RSS observations. Timings cover normalization through resolved-plan
construction against a prepared registry. Speech, HTTP, registry extraction,
physical I/O and scheduling are excluded.

| Candidate | Exact all cases | Exact supported execution | Fresh reserved exact | Wrong operations | Median / p95 |
| --- | --- | --- | --- | --- | --- |
| Existing parser adapter | 14/104 | 6/61 | 1/20 | 7 | 0.017 / 0.022 ms |
| A Keyword matching | 9/104 | 7/61 | 0/20 | 0 | 0.002 / 0.016 ms |
| B Revised grammar | 104/104 | 61/61 | 20/20 | 0 | 0.042 / 0.101 ms |

Exact matching includes stable rejection/clarification reasons; safe refusal with
the wrong reason still fails exact match, contributing to low baseline totals.
Separate execution coverage and safety metrics prevent conservative refusal from
masquerading as recognition. Category scores, predictions, writes and raw latency
samples are retained. For B, excluded-device writes, untouched-device writes,
ambiguous commands executed and invalid commands accepted were all **zero**.
Ten independently specified typed-intent resolver cases passed. Tests inspect
operations and order, not merely final power; two toggles require two writes.

| Candidate | Median candidate load | Median ready RSS increase | Model storage / added dependencies |
| --- | --- | --- | --- |
| Existing parser adapter | 68.14 ms | 12.71 MiB | 0 / 0 |
| A Keyword matching | 11.28 ms | 2.97 MiB | 0 / 0 |
| B Revised grammar | 11.51 ms | 3.05 MiB | 0 / 0 |

Load time excludes Python/psutil initialization and includes candidate imports
and registry preparation. RSS differences include registry, fixture-workload and
measurement overhead; they do not isolate every parser allocation. Peak RSS was
sampled every 5 ms plus explicit lifecycle samples; short peaks can be missed.
Median sampled peak increases equaled ready increases in this run.

Evaluation blocked Python socket connection, DNS and datagram-send functions.
An OS-level network-denied run could not start: this environment denied nested
`sandbox-exec` with `sandbox_apply: Operation not permitted`. Thus the tested
evidence is Python-level network interdiction and standard-library-only
interpretation; physically disconnected deployment testing remains outstanding.
No paid API, voice engine or physical device was invoked.

### Reproduce and deploy

Final regression checks: **691 Python tests passed**, one opt-in hardware test
skipped, two network tests excluded; **66 JavaScript tests passed**. Python
formatting/lint and frozen-fixture integrity checks passed. The Python suite
includes simulated execution of the original 84 labels plus plan ordering,
timeout survival, cancellation, shutdown, capacity, metadata changes and editor
classification checks. The fresh second split is evaluated by the standalone
harness and is not used for grammar unit-test tuning.

```sh
uv run --no-project python evaluation/interpretation/validate.py
BEAN_TEST_TUYA_HARDWARE=0 uv run --locked pytest -q -m 'not network'
node --test tests/*.cjs
uv run --locked python -m evaluation.interpretation.run \
  --passes 30 --startup-runs 10 --output /tmp/bean-interpretation-results.json
```

In this Mac sandbox, set `UV_CACHE_DIR=/private/tmp/bean-decision1-uv-cache` if the
default cache is inaccessible. On Windows, omit the shell environment assignment
and select a suitable output path. The checked-in evidence is not overwritten by
the example command. Hardware tests remain opt-in.

The permanent host is a dedicated Windows 11 mini computer, likely an OptiPlex;
CPU/RAM/model are unknown and no GPU is assumed. Repeat benchmarks there, including
combined kiosk, wake detection, speech recognition, synthesis and interpreter
memory/CPU. Combined voice usage and Windows execution were not measured here.

## Response

Accept B for the demonstrated domain. Reject A as the primary interpreter because
of its limited coverage and replace the legacy unsafe light scopes. Revise the
first grammar after two safe failures, preserving labels/results and reserving
new data before the correction. Defer C: no improvement is demonstrated or needed
on this pilot, and no comparative embedding resource result exists. Keep D
considered but unbenchmarked.

The fresh supported-command and enumerated resolver gates passed on this pilot;
deployment-hardware latency remains unverified. The small reserved sets share an
author with the design and do not establish reliability on arbitrary paraphrases.
Dimming, conditional/delayed commands, implicit requests and conversational
corrections remain unsupported. Complex ambiguity can require restating a command.
Further tuning on the second reserved set requires another fresh split and an
explicit record of that change.
