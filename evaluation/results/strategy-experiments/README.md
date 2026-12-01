# Saved strategy experiment evidence

These are captured results, not illustrative or regenerated values. See the
[writeup](../../../docs/strategy-experiments.md) for interpretation, limitations,
test links and reproduction commands. The runs occurred November 30, 2026 in
America/Chicago; JSON timestamps use UTC and therefore show December 1.

| Evidence | Saved artifact |
| --- | --- |
| First real Tuya plug trial; original ON state restored | [hardware-first.json](hardware-first.json) |
| Requested repeat; all four commands completed, original ON state restored | [hardware-repeat.json](hardware-repeat.json) |
| Initial two-browser verification, quoted in the writeup | [browser-first.json](browser-first.json) |
| Final two-browser verification, including saved comparison rows | [browser-final.json](browser-final.json) |
| 210 simulated trials, 5/10/5 ms read/write/confirmation delays | [simulation-fast.json](simulation-fast.json) |
| 21 simulated trials, 50/200/50 ms delays | [simulation-demo.json](simulation-demo.json) |
| Every command and I/O event from the fast-profile trials | [simulation-fast.json.gz](simulation-fast.json.gz) |
| Every command and I/O event from the demo-profile trials | [simulation-demo.json.gz](simulation-demo.json.gz) |
| Artifact SHA-256 checksums and uncompressed trace checksums | [manifest.json](manifest.json) |

Simulation summaries retain every trial's measured metrics and original run
metadata, including source hashes. Only the large `commands` and `io_events`
arrays are omitted from the readable summaries; the compressed files preserve
the complete original JSON bytes. No measurements were changed or rerun to create
this bundle. The source hashes describe the files at measurement time, which can
differ from the final files after formatting or later edits.

Inspect a full trace without installing another tool:

```sh
gzip -dc evaluation/results/strategy-experiments/simulation-fast.json.gz > /tmp/bean-full-trace.json
```

Hardware records contain only the generic device ID `light`, observed power,
command outcomes and timing. They contain no Tuya key, vendor device ID, IP
address or household configuration. They measure the existing backend, not the
experimental strategies. Null server timing fields mean the running older
backend did not expose those timestamps; client completion includes HTTP and
25 ms status polling. The first trial's setup/schema-recovery commands were not
recorded in that trial file and are disclosed in the writeup.

Both browser reports describe the simulator. They are not evidence of physical
hardware behavior. The final report's comparison-row check is enforced by
`scripts/check_strategy_demo.py`; the report itself records the broader browser
outcomes. All 231 simulation trials reported the expected final state.

## Matched Tuya follow-up

See [the hardware comparison](../../../docs/tuya-strategy-experiment.md) for
100 hardware and 100 matched simulation trials, reproduction commands, and
measurement definitions. `tuya-matched.json` contains full command, batch, and
I/O traces; `tuya-matched-summary.json` contains graph-ready aggregate rows;
`tuya-matched-events.jsonl` contains raw timed I/O events keyed by trial.
These follow-up artifacts have their own `tuya-matched-manifest.json`; the
original bundle manifest remains a record of the earlier experiment.
