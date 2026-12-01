# Concurrency contract and decisions

Approved baseline: `875bc98` / `bean-concurrency-baseline`. Failing regressions:
`f824d2b`. Implementation: `e710e0a`. Evaluation and demo: `098511c`.

## Decision 1: explicit acceptance order plus device ownership

`CommandScheduler.submit` has no suspension point. It checks capacity, assigns a
UUID and increasing sequence, captures predecessors for every target, and replaces
each target's completion tail in one event-loop turn. This is the acceptance
point, not HTTP arrival time, speech start time, or lock acquisition time.

A command awaits the previous tails of every device it targets. Thus every edge
points from a lower sequence to a higher sequence: dependency cycles cannot form.
Commands with disjoint targets have no dependency and may run concurrently. Whole
groups register all targets immediately; a later individual command cannot slip
ahead of a group member that has not started its socket operation yet.

The manager then acquires target locks in sorted ID order. Commands, confirmation
reads, polling publication, and initial device observations use these locks. No
command recursively calls another public lock-acquiring command method. Polls
publish individually under ownership; a slow peer does not delay another poll's
publication. Cached snapshots are copied on publication and on return to callers.

Rejected alternatives:

| Alternative | Tradeoff |
| --- | --- |
| One global execution lock | Simple correctness/performance baseline, but unrelated devices block each other. |
| Locks without explicit acceptance | Lock wait order does not specify group acceptance order; delayed group members can be overtaken. |
| Optimistic polling generations | Can discard stale results but needs command-start/end and poll-order handling; does not solve read-modify-write or group ordering. |
| One worker queue per device alone | Gives per-device FIFO, but groups still require a shared reservation/dependency rule. |

Python documents [lock waiter fairness](https://docs.python.org/3.12/library/asyncio-sync.html#asyncio.Lock)
and [task cancellation and shielding](https://docs.python.org/3.12/library/asyncio-task.html).
The scheduler supplies the application-level acceptance contract on top of those
primitives. No global lock is held across device I/O and no process is created for
each power command. Existing TinyTuya calls still run in threads.

### Scope and state semantics

- A target set is frozen at acceptance. Room membership changes do not retarget
  accepted work. Object identity identifies the accepted device incarnation.
- An edit/replacement invalidates queued work tied to the old incarnation; it
  fails explicitly. Removal is immediate in the registry. Already-started physical
  work may finish on the old device, but cannot publish into its replacement.
- Individual toggle reads actual adapter state while owning the device. Unknown
  state fails without sending a toggle-derived write.
- Room toggle uses the synchronized cache snapshot: all known online members ON
  means OFF; otherwise ON. Missing observations are initialized under ownership.
  Offline members do not decide the target but their explicit write outcomes are
  included. Mixed rooms become all ON; two toggles do not restore a mixed pattern.
- Explicit multi-device `device_ids` toggles each member individually. Room
  commands use the room-wide target rule. Both are represented independently in
  the sequential specification.
- A write is completed only after a confirming read matches its target. State
  mismatch, unavailable device, unsupported capability, or communication failure
  is a failed member outcome. There is no scheduler retry or rollback.
- Group members may complete at different times. Readers may see partial group
  progress. This is logical command ordering, not a physical transaction.
- Browser mutations invalidate older in-flight polls. Request sequence numbers
  reject reversed polls, and server epoch/revision fields reject older state and
  deletion snapshots within the same backend lifetime.

### Lifecycle and limits

Defaults are 256 outstanding commands, a 30-second execution deadline, and 1,024
retained completed records. Limits are constructor parameters. Capacity rejection
occurs before acceptance and returns HTTP 429; rejected requests receive no ID or
sequence. Group cardinality at the structured HTTP endpoint is bounded to 256.

Lifecycle: `queued -> running -> completed | failed | cancelled`. Queued
cancellation waits out predecessor dependencies before releasing its reservation,
so successors cannot jump over earlier work. `cancellation_requested` reports the
request immediately. An accepted command survives cancellation of its HTTP waiter.

Execution time excludes dependency waiting but includes lock waiting, all member
operations, and confirmation. On deadline/cancellation, the operation is cancelled
once and drained before reservations are released. An in-flight thread cannot be
forcibly killed. Status stays running during cleanup; completion may exceed the
nominal deadline. A physically attempted but unconfirmed operation is marked
uncertain, and its cache becomes unknown when appropriate. Unrelated commands can
continue. Shutdown rejects new work, cancels outstanding work, and drains it.

Partial group successes are retained alongside member errors. Public outcomes use
fixed error codes, never exception strings. Internal snapshots cannot mutate live
records. Completed history is bounded; a missing record may have expired.

## Decision 2: independent semantics and controlled interleavings

`evaluation/reference.py` imports no production code. It maps booleans and room
membership to sequential expected states and per-device write sequences. Known
expected fixtures cover mixed-room toggles and explicit group operations. The
simulated adapter owns separate physical state; it never asks the reference what
to return.

The stress runner accepts 100 operations before awaiting the burst, checks all
command IDs and sequences, every per-command result, final physical and cache
states, and each device's entire write sequence. Seeds determine initial state,
scope/action choices and response delays. A concurrent poll exercises publication.
Failure output records the seed; an output JSON also records failure metadata.

Faults use separately specified tests: partial success, unknown readback, timeout,
cancelled waiters, cancelled dependency chains, cleanup delays, capacity exhaustion,
shutdown, and replacement devices. Events and deferred promises force the relevant
interleavings. Deadline tests use actual deadlines; they do not guess race timing.

The performance baseline submits and awaits the same real manager/scheduler one
device at a time. The concurrent variant submits both independent devices. Both
include 200 ms power writes, immediate confirmation reads, and scheduling overhead.
Raw samples and medians are recorded. Bean already had independent-device overlap;
this benchmark establishes retained parallelism, not a new speedup over baseline
Bean. Acceptance remains median <=300 ms for the concurrent variant.

## API compatibility

Existing device/room command routes retain their state/list response bodies and
add `X-Command-ID` and `X-Command-Status`. State snapshots add `epoch` and `revision`.
An invalidated command with no state returns 409 with its command ID. Room responses
contain available states; the command record contains every member outcome.

`POST /api/commands` returns 202 and a queued record immediately:

```json
{"device_ids": ["desk", "porch"], "action": "on"}
```

Or submit `{"room":"Bedroom","action":"toggle"}`. Use
`GET /api/commands/{id}` to observe and `DELETE /api/commands/{id}` to request
cancellation. The latter never promises to undo physical changes. Use the
structured endpoint when the client needs a receipt before execution finishes.
Legacy synchronous callers that disconnect before receiving an ID cannot recover
that receipt automatically. Repeated POSTs are distinct commands, not retries
deduplicated by the server.

The assistant submits one scheduler operation for each whole group and includes
its ID in normal results. It no longer rejects independent device requests merely
because another assistant device command is running. Non-device assistant work
retains its existing busy handling. Voice microphone/session behavior is unchanged.

## Live demonstration follow-up

The interactive simulator uses the same manager, scheduler, structured commands,
and assistant service as the application. Its separate page refreshes every
200 ms and shows observed command records from both windows. Simulator controls
change adapter availability and delay under device ownership; reset rejects active
work. They are only mounted by `evaluation.demo`, never the physical backend.

The alternative was to rely on the existing fixed macro and its final PASS labels.
The live check instead sends a slow Desk command from Window A and a fast Porch
command from Window B, then compares backend start/end times and state in both
browser contexts. Porch finished while Desk was still executing. A Bedroom ON
followed by Desk OFF also finished in acceptance order with Desk OFF and Bedside
ON. Accepted: interactive controls plus observable shared history. Retained: the
macro for repeatable checks. Rejected: treating simulated delays as a measurement
of physical-device latency. Reproduction is in `scripts/check_live_demo.py`.

The assistant extension uses three explicit forms: room toggle, offline query,
and global OFF with exactly one excluded device. Exclusions resolve by the same
ID/name rules as individual commands before any work is submitted. Unknown and
ambiguous exclusions return clarification without a write. Room toggles submit
one protected room decision. Offline queries report cached observations and make
no writes. Compound, delayed, conditional, and multi-exclusion requests remain
outside the grammar. The manual fixture file and mutation check distinguish exact
target selection from merely plausible final state.

## Limits of the evidence

Single process/event loop only; no cross-worker or distributed synchronization.
Queues/history are in memory and disappear on restart. External wall switches,
vendor apps, other Bean processes, and maintenance scripts are outside ownership.
Room decisions use last known observations, not a simultaneous physical snapshot.
Browser revision guarantees apply within a backend lifetime; reload after restart.
An indefinitely stuck native call can keep its own resource reserved. Timing
results describe simulated I/O on this machine, not a physical network guarantee.
No real lights or microphone/speaker interactions were evaluated in this work.

Existing device APIs are unauthenticated. Local Google OAuth files are plaintext,
and older README history contains personal examples. The repository is not being
published; credential/personal-data history cleanup requires a separate deliberate
publication pass. No secrets are needed by the correctness demo.
