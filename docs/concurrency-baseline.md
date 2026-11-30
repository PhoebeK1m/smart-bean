# Approved starting point

The user approved committing existing work and tagging it locally, without any
push. `bean-concurrency-baseline` identifies commit `875bc98` (pre-project parser,
assistant and dashboard changes). Its parent is `43fe492`, “working voice
activation”. Neither commit is a new concurrency contribution.

Before implementation, the tagged working tree passed 272 Python tests with one
hardware-only test skipped, and 43 JavaScript tests. Commands:

```sh
BEAN_TEST_TUYA_HARDWARE=0 uv run --no-sync pytest -q
node --test tests/*.cjs
```

The existing weather suite has two network-dependent tests. Device correctness
checks use synthetic configurations, never household configurations or keys.

## Actual failing evidence

Before any production changes, `uv run --no-sync pytest -q
tests/test_concurrency.py --tb=short` produced **6 failed, 4 passed**:

- Two and 100 concurrent room toggles left both initially OFF devices ON.
- A delayed poll batch replaced the cache's confirmed ON with OFF.
- A later OFF overtook the assistant's verification of a successful ON.
- Add-device's initial observation did not exclude a newer command.
- A command waiting on an old lock operated on a replacement with the same ID.

The four passing controls were individual toggle counts 2/100/101 and independent
device overlap. Those capabilities already existed.

`node --test tests/test_device_state_ui.cjs` failed its one assertion: a delayed
HTTP poll replaced the completed command's ON response with OFF in browser state.

These failures are expected evidence at the regression-test commit, not passing
acceptance results. Tests use Events, ready-queue checkpoints, and deferred
promises rather than timing guesses. They remain assertions of correct behavior.

## Approved decisions

- One backend process, centralized command acceptance and per-device dependencies.
- Shared per-device ownership covers observation publication and entire commands.
- Room toggle: all known online members ON means OFF; otherwise ON. Mixed rooms
  do not recover their original mixture after two toggles.
- Accepted commands survive client disconnects; explicit cancellation is separate.
- Boolean power scope; voice redesign deferred.
- Independent sequential reference, 1,000 seeded bursts of 100 requests, zero
  missing/duplicate executions, and a median <=300 ms for two independent devices
  with 200 ms simulated power writes. Timing includes confirmation reads, which
  are immediate in this benchmark. All overhead is included.

## Investigation limitations

No physical lights, real speech, performance measurements, or stress results were
claimed during investigation. The initial path audit covered seven reachable
commits but was not a complete historical secret-content audit. Local OAuth JSON
files are unencrypted; device APIs have no authentication. Publication requires
separate credential and personal-data cleanup. Nothing is pushed by this work.
