"""Comparison adapters. Neither obtains labels from the production interpreter."""

import re

from app.assistant.interpretation import (
    Intent,
    Registry,
    Result,
    Selector,
    Step,
    normalize,
    resolve,
    unarticle,
)


def keyword(message: str, registry: Registry) -> Result:
    """One explicit power keyword plus exact target lookup, no compositional NLP."""
    text = normalize(message).rstrip(".!?")
    match = re.fullmatch(r"(?:turn|switch|power) (on|off) (.+)", text)
    if not match:
        return Result("reject", reason="unsupported_command")
    action, target = match[1], unarticle(match[2])
    # Refuse every extra logical qualifier, even if a known target is present.
    if re.search(r"\b(?:except|and|but|not|if|then|tomorrow|only|apart)\b", target):
        return Result("reject", reason="unsupported_command")
    exact = registry.exact(target)
    if exact:
        selector = Selector("reference", target)
    elif target in {"everything", "devices"}:
        selector = Selector("all")
    elif target in {"lights", "lamps", "fans", "plugs"}:
        selector = Selector(
            "category",
            {"lights": "light", "lamps": "light", "fans": "fan", "plugs": "plug"}[
                target
            ],
            subtype="lamp" if target == "lamps" else None,
        )
    elif target.endswith(" lights") and target[:-7] in registry.rooms:
        selector = Selector("category", "light", (target[:-7],))
    else:
        return Result("clarification", reason="unknown_target")
    return resolve((Intent(action, (selector,)),), registry)


def legacy(message: str, registry: Registry) -> Result:
    """Adapt the preserved 37e552f parser and its original scope semantics.

    The parser file remains unchanged; scope lookup below mirrors the pre-change
    AssistantService, including its unsafe interpretation of lights as all switches.
    """
    from app.assistant.commands import parse_message

    def original_matches(target):
        target = normalize(target)
        matches = {d.id for d in registry.devices if normalize(d.id) == target}
        if not matches:
            matches = {
                d.id
                for d in registry.devices
                if target in {normalize(d.name), normalize(f"{d.room or ''} {d.name}")}
            }
        if not matches and target.startswith("the "):
            matches = {
                d.id for d in registry.devices if normalize(d.name) == target[4:]
            }
        return matches

    command = parse_message(message)
    if command is None:
        return Result("reject", reason="unsupported_command")
    if command.tool in {"set_device", "device_state"}:
        matches = original_matches(command.target)
        if len(matches) != 1:
            return Result(
                "clarification",
                reason="ambiguous_target" if matches else "unknown_target",
                candidate_device_ids=tuple(sorted(matches)),
            )
        ids = tuple(matches)
        if command.tool == "device_state":
            return Result("query", device_ids=ids)
        return Result("execute", steps=(Step("on" if command.on else "off", ids),))
    if command.tool in {"set_room", "toggle_room"}:
        ids = tuple(
            sorted(
                d.id
                for d in registry.devices
                if d.room and normalize(d.room) == normalize(command.target)
            )
        )
        if not ids:
            return Result("clarification", reason="unknown_target")
        action = (
            "toggle" if command.tool == "toggle_room" else "on" if command.on else "off"
        )
        return Result(
            "execute",
            steps=(
                Step(action, ids, toggle_mode="group" if action == "toggle" else None),
            ),
        )
    if command.tool == "set_all":
        ids = {d.id for d in registry.devices if "switch" in d.capabilities}
        excluded = set()
        if command.exclude:
            excluded = original_matches(command.exclude)
            if len(excluded) != 1:
                return Result(
                    "clarification",
                    reason="ambiguous_exclusion" if excluded else "unknown_exclusion",
                    candidate_device_ids=tuple(sorted(excluded)),
                )
        ids -= excluded
        if not ids:
            return Result("clarification", reason="unknown_target")
        return Result(
            "execute",
            steps=(
                Step(
                    "on" if command.on else "off",
                    tuple(sorted(ids)),
                    tuple(sorted(excluded)),
                ),
            ),
        )
    return Result("reject", reason="unsupported_command")
