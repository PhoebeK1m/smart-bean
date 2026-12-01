# Revised slide text 3 through 6

## Slide 3 Decision 1 Offline command interpretation

**Choice and alternative:** We chose a deterministic grammar with confirmation-only fuzzy suggestions. We compared the existing interpreter and keyword matching; embeddings and LLMs were considered but not benchmarked.

**Change:** We added category-safe scopes, exclusions and ordered compound plans. Labels were frozen under approved policies before implementation.

**Evidence and result:** Grammar matched **104/104** synthetic labels; existing interpreter **14/104**, keywords **9/104**. Legacy produced **7 unintended writes across 5 cases**; grammar and keywords produced zero. The first reserved set scored **18/20**; after two safe fixes, a separate new reserved set scored **20/20**. Overall totals include development/regression, and reserved labels share the parser's author. Grammar latency: **0.041875 ms median, 0.100792 ms P95**, 3,120 timed samples on the development Mac.

**Our response:** Keep the parser for the evaluated domain. Defer embeddings because current pilot criteria were met—not because embeddings were proven inferior. Next: independent unseen language and Windows deployment measurements.

Evidence: [results](https://github.com/PhoebeK1m/smart-bean/blob/006a59f5fd7847da483b8694d635a5136c5d1b4c/evaluation/interpretation/results.json) · [correction diff](https://github.com/PhoebeK1m/smart-bean/blob/006a59f5fd7847da483b8694d635a5136c5d1b4c/evaluation/interpretation/v1-to-v2.patch) · [`2fac4e8`](https://github.com/PhoebeK1m/smart-bean/commit/2fac4e8ed149c0c334dd999de0a459509c083f4c)

## Slide 4 Decision 2 Preserve actions during concurrent device control

**Choice and alternative:** Accept concurrent requests; order conflicting device sets and overlap independent ones. Coalescing can reduce writes by omitting intermediate physical actions.

**Change:** Central scheduling and shared device ownership protect the complete read–modify–write, confirmation and publication. Alternative strategies remain simulated experiments.

**Evidence and result:** On my real Tuya device, two concurrent toggles reported **ON → OFF → ON**, in both trials. In the repeat, receipts took **2.07 / 3.43 ms**; completions were observed after **370.64 / 761.35 ms** from each submission. Execution-start times were not recorded. In simulation, 100 toggles produced **100 writes** under ordered execution versus **0** when coalesced; both ended OFF. All **231 strategy trials** matched their specified final state.

**Our response:** Retain individual-action execution. Broader evidence comes from **100,000 reference-checked simulated commands** and a nine-sample independent-device benchmark: **205.238 ms concurrent vs 407.809 ms serial** median. One physical device does not prove multi-device hardware concurrency.

Evidence: [real-device repeat](https://github.com/PhoebeK1m/smart-bean/blob/ce52439f265614d7a811d0ec39887ebf11f967fa/evaluation/results/strategy-experiments/hardware-repeat.json) · [strategy results](https://github.com/PhoebeK1m/smart-bean/blob/ce52439f265614d7a811d0ec39887ebf11f967fa/evaluation/results/strategy-experiments/simulation-fast.json) · [reference and timing results](https://github.com/PhoebeK1m/smart-bean/blob/0780ca13a34f6f70f2fecb492f9b86c8f79e5b62/evaluation/results/concurrency.json) · [`e710e0a`](https://github.com/PhoebeK1m/smart-bean/commit/e710e0a5701df9fb39c7db143b4e4e29f968514d)

## Slide 5 Debugging story Stale poll overwrites confirmed state

**Symptom:** After a successful ON, the simulated light stayed ON but its shared cache returned to OFF.

**Finding the cause:** An Event-controlled test captured A=OFF, held device B's poll, completed A=ON, then released B. The original batch published A's old observation afterward. The confirmed command and physical ON state excluded a failed ON; the direct manager test excluded browser rendering and language interpretation.

**Fix:** Publish each polling observation under the same per-device ownership as commands and confirmation. A slow unrelated device can no longer delay A's old publication past A's command.

**Check and result:** The single stale-poll regression changed **0/1 → 1/1**: final physical/cache state **ON/OFF → ON/ON**. The identical original ten-test file changed **4 passes/6 failures → 10 passes/0 failures** across several concurrency fixes, not the polling fix alone.

Evidence: [`f824d2b`](https://github.com/PhoebeK1m/smart-bean/commit/f824d2b06635dd0f963c8b177c74ca31c004e6b1) failing tests · [`e710e0a`](https://github.com/PhoebeK1m/smart-bean/commit/e710e0a5701df9fb39c7db143b4e4e29f968514d) fix · [reproduced states and test results](https://github.com/PhoebeK1m/smart-bean/blob/9ac7adedaed3201fb5cb540270b96ed12a7ad3de/evaluation/results/submission-verification.json)

## Slide 6 What remains Repeated wake words

**A case we cannot handle:** A second “Hey Bean” cannot start another interaction in the same browser while the first is recording, transcribing or awaiting its assistant/device result. The current `canListen` guard pauses wake capture while those states are busy.

**What our checks do not establish:** Structured-command scheduler tests and mocked voice cleanup tests do not prove repeated spoken requests can be accepted during device execution, with one microphone owner, no duplicate submissions and no speaker-triggered wake events.

**Next test or change:** Add an explicit voice-session lifecycle and separate microphone ownership from accepted device work. Re-arm after acceptance when audio coordination permits. Force repeated detections, delayed transcription, slow commands, failures and cancellation; verify ≤1 recording and account for every accepted submission, then test a real microphone/speaker. This remains future work.

Evidence: [listening guard](https://github.com/PhoebeK1m/smart-bean/blob/2fac4e8ed149c0c334dd999de0a459509c083f4c/app/static/js/app.js#L1390) · [wake lifecycle](https://github.com/PhoebeK1m/smart-bean/blob/43fe49225de5cf9a0d97b57d6cb302bcc2ba52eb/app/static/js/wake.js#L86) · [transcription handoff](https://github.com/PhoebeK1m/smart-bean/blob/63ec25d6de868e50bcc61d10139b21e1076d74c5/app/static/js/voice.js#L204)
