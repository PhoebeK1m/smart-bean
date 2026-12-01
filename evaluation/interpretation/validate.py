"""Check fixture integrity without importing any production interpreter code.

This checks the authored data contract, not the correctness of English labels.
"""

import hashlib
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def require(condition, context):
    if not condition:
        raise ValueError(context)


def check_ids(values, known, context):
    require(isinstance(values, list), f"{context}: expected an ID list")
    require(values == sorted(set(values)), f"{context}: duplicate/unsorted IDs")
    require(set(values) <= known, f"{context}: unknown IDs")


def validate_case(case, registry, known):
    label = case["id"]
    require(case["registry"] == registry["registry_id"], f"{label}: registry")
    require(case["input"].strip(), f"{label}: empty input")
    require(case["category"], f"{label}: missing category")
    require(case["label_status"] == "approved_policy", f"{label}: approval status")
    require(
        set(case["policy_dependencies"]) <= {f"S{i}" for i in range(1, 10)},
        f"{label}: unknown policy",
    )
    state = dict(registry["initial_states"][case["initial_state"]])
    expected = case["expected"]
    operations = case["expected_operations"]
    kind = expected["kind"]
    require(
        kind in {"execute", "query", "clarification", "reject", "noop"},
        f"{label}: unknown result kind",
    )
    require(
        case["supported_unambiguous"] == (kind == "execute"),
        f"{label}: execution-subset membership",
    )
    touched = set()
    if kind == "execute":
        steps = expected["steps"]
        require(len(steps) == len(operations) > 0, f"{label}: missing stages")
        for index, (step, writes) in enumerate(zip(steps, operations)):
            context = f"{label} stage {index}"
            targets = step["device_ids"]
            exclusions = step["excluded_device_ids"]
            check_ids(targets, known, context)
            check_ids(exclusions, known, context)
            require(targets, f"{context}: empty executable step")
            require(not set(targets) & set(exclusions), f"{context}: excluded write")
            require(set(writes) == set(targets), f"{context}: plan/write mismatch")
            require(
                all(type(on) is bool for on in writes.values()),
                f"{context}: non-boolean write",
            )
            action = step["action"]
            require(action in {"on", "off", "toggle"}, f"{context}: unsupported action")
            if action == "toggle":
                mode = step["toggle_mode"]
                require(mode in {"individual", "group"}, f"{context}: toggle mode")
                toggled = (
                    {id: not state[id] for id in targets}
                    if mode == "individual"
                    else dict.fromkeys(targets, not all(state[id] for id in targets))
                )
                require(writes == toggled, f"{context}: inconsistent toggle label")
            else:
                require("toggle_mode" not in step, f"{context}: spurious toggle mode")
                require(
                    all(on == (action == "on") for on in writes.values()),
                    f"{context}: inconsistent power label",
                )
            state.update(writes)
            touched.update(writes)
    else:
        require(not operations and "steps" not in expected, f"{label}: unsafe writes")
        if kind == "query":
            require(expected["query"] == "power_state", f"{label}: unsupported query")
            check_ids(expected["device_ids"], known, label)
        else:
            require(expected["reason"], f"{label}: missing explanation")
        if "candidate_device_ids" in expected:
            check_ids(expected["candidate_device_ids"], known, label)
    check_ids(case["expected_unchanged"], known, label)
    require(
        set(case["expected_unchanged"]) == known - touched,
        f"{label}: unchanged set must mean never written, not just same final power",
    )


def main():
    manifest = json.loads((ROOT / "manifest.json").read_text())
    for name, digest in manifest["files"].items():
        require(
            hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == digest,
            f"{name}: frozen labels changed",
        )
    registry = json.loads((ROOT / "registry.json").read_text())
    devices = registry["devices"]
    known = {device["id"] for device in devices}
    require(len(known) == len(devices) == 11, "Registry must have 11 unique devices")
    require(sum(d["category"] == "light" for d in devices) == 9, "Expected 9 lights")
    require(len({d["room"] for d in devices}) == 4, "Expected 4 rooms")
    require(
        all(d["online"] for d in devices), "These state labels assume online devices"
    )
    for name, state in registry["initial_states"].items():
        require(set(state) == known, f"{name}: incomplete initial state")
        require(all(type(on) is bool for on in state.values()), f"{name}: state type")

    ids = set()
    split_inputs = {}
    for split in ("development", "heldout", "policy", "heldout_v2"):
        path = ROOT / f"{split}.jsonl"
        cases = [json.loads(line) for line in path.read_text().splitlines()]
        require(len(cases) >= (40 if split == "development" else 1), f"{split}: size")
        signatures = set()
        for case in cases:
            require(case["id"] not in ids, f"Duplicate ID: {case['id']}")
            ids.add(case["id"])
            signature = (case["input"].casefold(), case["initial_state"])
            require(signature not in signatures, f"{split}: duplicate case")
            signatures.add(signature)
            validate_case(case, registry, known)
        split_inputs[split] = {text for text, _ in signatures}
        counts = Counter(case["expected"]["kind"] for case in cases)
        print(f"{split}: {len(cases)} valid records; {dict(counts)}")
    require(
        not split_inputs["heldout"]
        & (split_inputs["development"] | split_inputs["policy"]),
        "Held-out inputs overlap other splits",
    )
    require(
        not split_inputs["heldout_v2"]
        & set().union(
            *(values for split, values in split_inputs.items() if split != "heldout_v2")
        ),
        "Revision held-out inputs overlap earlier splits",
    )
    for path in sorted([ROOT / "registry.json", *ROOT.glob("*.jsonl")]):
        print(f"sha256 {path.name}: {hashlib.sha256(path.read_bytes()).hexdigest()}")


if __name__ == "__main__":
    main()
