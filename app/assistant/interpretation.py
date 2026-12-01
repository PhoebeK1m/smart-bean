"""Offline command language and scope resolution; no I/O or device state reads.

The grammar composes clauses, selectors, exclusions and repetitions. Resolution
is a separate operation over immutable registry entries. Similarity can suggest
a correction but cannot create an executable plan.
"""

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Literal

Action = Literal["on", "off", "toggle"]
MAX_STEPS = 16


def normalize(text: str) -> str:
    return " ".join(text.casefold().replace("’", "'").split())


def unarticle(text: str) -> str:
    return re.sub(r"^(?:(?:the|my|all(?: the| my)?|every) )+", "", text).strip()


@dataclass(frozen=True)
class Device:
    id: str
    name: str
    room: str | None = None
    category: str | None = None
    subtype: str | None = None
    capabilities: tuple[str, ...] = ("switch",)


@dataclass(frozen=True)
class Selector:
    kind: Literal["reference", "room", "category", "all"]
    value: str = ""
    rooms: tuple[str, ...] = ()
    subtype: str | None = None
    singular: bool = False


@dataclass(frozen=True)
class Intent:
    action: str
    include: tuple[Selector, ...]
    exclude: tuple[Selector, ...] = ()
    repeat: int = 1


@dataclass(frozen=True)
class Step:
    action: Action
    device_ids: tuple[str, ...]
    excluded_device_ids: tuple[str, ...] = ()
    toggle_mode: Literal["individual", "group"] | None = None

    def as_dict(self):
        result = {
            "action": self.action,
            "device_ids": list(self.device_ids),
            "excluded_device_ids": list(self.excluded_device_ids),
        }
        if self.toggle_mode:
            result["toggle_mode"] = self.toggle_mode
        return result


@dataclass(frozen=True)
class Result:
    kind: str
    steps: tuple[Step, ...] = ()
    reason: str | None = None
    candidate_device_ids: tuple[str, ...] = ()
    device_ids: tuple[str, ...] = ()

    def as_dict(self):
        result = {"kind": self.kind}
        if self.kind == "execute":
            result["steps"] = [step.as_dict() for step in self.steps]
        elif self.kind == "query":
            result.update(query="power_state", device_ids=list(self.device_ids))
        else:
            result["reason"] = self.reason
            if self.candidate_device_ids:
                result["candidate_device_ids"] = list(self.candidate_device_ids)
        return result


class Unresolved(Exception):
    def __init__(self, reason, candidates=(), kind="clarification"):
        self.result = Result(
            kind, reason=reason, candidate_device_ids=tuple(sorted(candidates))
        )


class Registry:
    def __init__(self, devices):
        self.devices = tuple(devices)
        self.by_id = {d.id: d for d in self.devices}
        if len(self.by_id) != len(self.devices):
            raise ValueError("Duplicate registry IDs")
        self.rooms = {normalize(d.room) for d in self.devices if d.room}

    def exact(self, text):
        text = normalize(text)
        ids = {d.id for d in self.devices if normalize(d.id) == text}
        if ids:
            return ids
        text = unarticle(text)
        return {
            d.id
            for d in self.devices
            if text in {normalize(d.name), normalize(f"{d.room or ''} {d.name}")}
        }

    def qualified(self, text):
        """Match category-qualified names with singular or plural qualifiers."""
        text = unarticle(normalize(text))
        matches, unclassified = set(), set()
        for noun, (category, subtype, _) in CATEGORIES.items():
            if category == "device" or not text.endswith(" " + noun):
                continue
            name = text[: -(len(noun) + 1)]
            # The display name may already contain the qualifier: both
            # "Porch" and "Porch Light" accept "Porch lights".
            names = {name} | {
                f"{name} {variant}"
                for variant, (other_category, other_subtype, _) in CATEGORIES.items()
                if (other_category, other_subtype) == (category, subtype)
            }
            for device in self.devices:
                if normalize(device.name) not in names:
                    continue
                if device.category is None or (
                    device.category == category
                    and subtype is not None
                    and device.subtype is None
                ):
                    unclassified.add(device.id)
                elif device.category == category and (
                    subtype is None or device.subtype == subtype
                ):
                    matches.add(device.id)
        return matches, unclassified

    def correction(self, text, *, room=False):
        # Small registries need no additional fuzzy-matching dependency. Use a
        # full-string score and a margin, never substring/token-set matching.
        text = unarticle(text)
        aliases = {}
        for d in self.devices:
            names = [d.room] if room else [d.id, d.name, f"{d.room or ''} {d.name}"]
            for name in names:
                if name:
                    aliases.setdefault(normalize(name), set()).add(d.id)
        scores = sorted(
            ((SequenceMatcher(None, text, name).ratio(), name) for name in aliases),
            reverse=True,
        )
        if scores and scores[0][0] >= (0.75 if room else 0.8):
            best = aliases[scores[0][1]]
            runner_up = next(
                (score for score, name in scores[1:] if aliases[name] != best), 0
            )
            if scores[0][0] - runner_up >= 0.08:
                return best
        return set()

    def room_ids(self, text):
        room = unarticle(text)
        matches = {d.id for d in self.devices if d.room and normalize(d.room) == room}
        if not matches:
            candidates = self.correction(room, room=True)
            if candidates:
                raise Unresolved("confirm_correction", candidates)
            raise Unresolved("unknown_target")
        return matches

    def select(self, selector, context=None):
        if selector.kind == "all":
            return {d.id for d in self.devices if "switch" in d.capabilities}, True
        if selector.kind == "room":
            return self.room_ids(selector.value), True
        if selector.kind == "reference":
            matches = self.exact(selector.value)
            if not matches:
                matches, unclassified = self.qualified(selector.value)
                if unclassified:
                    raise Unresolved("unclassified_devices", unclassified)
                if matches:
                    # A qualified device name may also identify a room/category.
                    # Resolve both meanings, including missing category metadata.
                    text = unarticle(normalize(selector.value))
                    for noun in CATEGORIES:
                        if not text.endswith(" " + noun):
                            continue
                        room = text[: -(len(noun) + 1)]
                        if room not in self.rooms:
                            continue
                        try:
                            scope, _ = self.select(category_selector(noun, (room,)))
                        except Unresolved as exc:
                            if exc.result.reason == "unknown_target":
                                continue
                            if exc.result.reason == "ambiguous_target":
                                raise Unresolved(
                                    "ambiguous_target",
                                    matches | set(exc.result.candidate_device_ids),
                                ) from None
                            raise
                        if scope != matches:
                            raise Unresolved("ambiguous_target", scope | matches)
            if len(matches) > 1:
                raise Unresolved("ambiguous_target", matches)
            if matches:
                return matches, False
            if unarticle(selector.value) in self.rooms:
                return self.room_ids(selector.value), True
            candidates = self.correction(selector.value)
            if candidates:
                raise Unresolved("confirm_correction", candidates)
            raise Unresolved("unknown_target")
        if selector.kind != "category":
            raise Unresolved("invalid_selector", kind="reject")
        if selector.value not in {"light", "fan", "plug", "device"}:
            raise Unresolved("invalid_selector", kind="reject")
        pool = set(self.by_id)
        if selector.rooms:
            try:
                pool = set().union(*(self.room_ids(room) for room in selector.rooms))
            except Unresolved as exc:
                if exc.result.reason == "confirm_correction":
                    candidates = {
                        id
                        for id in exc.result.candidate_device_ids
                        if (
                            selector.value == "device"
                            or self.by_id[id].category == selector.value
                        )
                        and (
                            selector.subtype is None
                            or self.by_id[id].subtype == selector.subtype
                        )
                    }
                    raise Unresolved("confirm_correction", candidates) from None
                raise
        elif selector.singular and context is not None:
            # "...in the bedroom except the fan" binds its singular category
            # inside the explicit included scope. Outside references still fail.
            local = {id for id in context if self.by_id[id].category == selector.value}
            if local:
                pool = set(context)
        if selector.value != "device":
            unknown = {id for id in pool if self.by_id[id].category is None}
            if unknown:
                raise Unresolved("unclassified_devices", unknown)
        if selector.subtype is not None:
            unknown = {
                id
                for id in pool
                if self.by_id[id].category == selector.value
                and self.by_id[id].subtype is None
            }
            if unknown:
                raise Unresolved("unclassified_devices", unknown)
        matches = {
            id
            for id in pool
            if (selector.value == "device" or self.by_id[id].category == selector.value)
            and (selector.subtype is None or self.by_id[id].subtype == selector.subtype)
        }
        if selector.singular and len(matches) > 1:
            raise Unresolved("ambiguous_target", matches)
        if not matches:
            raise Unresolved("unknown_target")
        return matches, not selector.singular


def resolve(intents: tuple[Intent, ...], registry: Registry) -> Result:
    """Resolve typed intents completely before producing any executable steps."""
    steps = []
    antecedent = None
    try:
        for intent in intents:
            if intent.action not in {"on", "off", "toggle", "query"}:
                raise Unresolved("unsupported_command", kind="reject")
            if not 1 <= intent.repeat <= MAX_STEPS:
                raise Unresolved("invalid_parameter", kind="reject")
            included, grouped = set(), False
            for selector in intent.include:
                if selector.kind == "reference" and selector.value == "it":
                    if antecedent is None:
                        raise Unresolved("missing_antecedent")
                    if len(antecedent) != 1:
                        raise Unresolved("ambiguous_pronoun", antecedent)
                    ids, group = antecedent, False
                else:
                    ids, group = registry.select(selector)
                included.update(ids)
                grouped |= group
            if not included:
                raise Unresolved("unknown_target")
            excluded = set()
            for selector in intent.exclude:
                try:
                    ids, _ = registry.select(selector, context=included)
                except Unresolved as exc:
                    reason = {
                        "unknown_target": "unknown_exclusion",
                        "ambiguous_target": "ambiguous_exclusion",
                    }.get(exc.result.reason, exc.result.reason)
                    raise Unresolved(reason, exc.result.candidate_device_ids) from None
                if not ids & included:
                    raise Unresolved("outside_scope_exclusion", ids)
                excluded.update(ids)
            targets = included - excluded
            if any("switch" not in registry.by_id[id].capabilities for id in targets):
                raise Unresolved("unsupported_capability", kind="reject")
            if intent.action == "query":
                if len(intents) != 1 or intent.repeat != 1 or intent.exclude:
                    raise Unresolved("unsupported_command", kind="reject")
                return Result("query", device_ids=tuple(sorted(targets)))
            antecedent = targets
            if targets:
                mode = (
                    ("group" if grouped else "individual")
                    if intent.action == "toggle"
                    else None
                )
                step = Step(
                    intent.action, tuple(sorted(targets)), tuple(sorted(excluded)), mode
                )
                steps.extend([step] * intent.repeat)
            if len(steps) > MAX_STEPS:
                raise Unresolved("invalid_parameter", kind="reject")
        return (
            Result("execute", steps=tuple(steps))
            if steps
            else Result("noop", reason="empty_selection")
        )
    except Unresolved as exc:
        return exc.result


CATEGORIES = {
    "light": ("light", None, True),
    "lights": ("light", None, False),
    "lamp": ("light", "lamp", True),
    "lamps": ("light", "lamp", False),
    "ceiling light": ("light", "ceiling", True),
    "ceiling lights": ("light", "ceiling", False),
    "fan": ("fan", None, True),
    "fans": ("fan", None, False),
    "plug": ("plug", None, True),
    "plugs": ("plug", None, False),
    "device": ("device", None, True),
    "devices": ("device", None, False),
}
ACTION_START = r"(?:turn|switch|power|set|toggle|kill|shut|enable|disable|activate|deactivate|make sure|dim)\b"


def category_selector(text, rooms=(), *, quantified=False):
    value, subtype, singular = CATEGORIES[text]
    return Selector("category", value, rooms, subtype, singular and not quantified)


def selectors(text: str, registry: Registry, inherited=None) -> tuple[Selector, ...]:
    text = text.strip()
    quantified = bool(re.match(r"^(?:all|every)\b", text))
    text = unarticle(text)
    if not text:
        raise Unresolved("incomplete_clause", kind="reject")
    if quantified and text in CATEGORIES and text not in {"device", "devices"}:
        return (category_selector(text, quantified=True),)
    exact = registry.exact(text)
    if exact:
        # Explicit IDs retain priority. A display name that also denotes a room
        # or room/category scope needs clarification when its targets differ.
        if text not in {normalize(d.id) for d in registry.devices}:
            scope = {
                d.id for d in registry.devices if d.room and normalize(d.room) == text
            }
            for noun, (category, subtype, _) in CATEGORIES.items():
                if (
                    text.endswith(" " + noun)
                    and text[: -(len(noun) + 1)] in registry.rooms
                ):
                    room = text[: -(len(noun) + 1)]
                    scope |= {
                        d.id
                        for d in registry.devices
                        if d.room
                        and normalize(d.room) == room
                        and (category == "device" or d.category == category)
                        and (subtype is None or d.subtype == subtype)
                    }
            if scope and scope != exact:
                raise Unresolved("ambiguous_target", scope | exact)
        return (Selector("reference", text),)
    qualified, unclassified = registry.qualified(text)
    if qualified or unclassified:
        return (Selector("reference", text),)
    if text in {"everything", "devices", "device", "everywhere"}:
        return (Selector("all"),)
    if text.endswith(" everywhere"):
        return selectors(text.removesuffix(" everywhere"), registry)
    if text in CATEGORIES:
        return (category_selector(text, quantified=quantified),)
    room = re.fullmatch(r"(?:everything|devices) in (.+)|room (.+)", text)
    if room:
        return tuple(
            Selector("room", unarticle(part))
            for part in (room[1] or room[2]).split(" and ")
        )
    for noun in sorted(CATEGORIES, key=len, reverse=True):
        prefix = noun + " in "
        if text.startswith(prefix):
            rooms = tuple(
                unarticle(part) for part in text[len(prefix) :].split(" and ")
            )
            return (category_selector(noun, rooms, quantified=quantified),)
        suffix = " " + noun
        if text.endswith(suffix):
            prefix = text[: -len(suffix)]
            # A room union is shared by the trailing category. If the prefix
            # itself contains a category, it is instead a union of selectors.
            if not any(
                re.search(rf"\b{re.escape(cat)}\b", prefix) for cat in CATEGORIES
            ):
                rooms = tuple(unarticle(part) for part in prefix.split(" and "))
                if len(rooms) == 1 or all(room in registry.rooms for room in rooms):
                    return (category_selector(noun, rooms, quantified=quantified),)
    if inherited and text.endswith(" one"):
        return (
            Selector(
                "category",
                inherited.value,
                (unarticle(text[:-4]),),
                inherited.subtype,
                True,
            ),
        )
    if " and " in text:
        return tuple(
            s
            for part in text.split(" and ")
            for s in selectors(part, registry, inherited)
        )
    return (Selector("reference", text),)


def prepare(message: str) -> str:
    text = normalize(message).rstrip(".!?").strip()
    text = re.sub(r"^(?:(?:hey bean[, ]+|please |(?:can|could|would) you ))+", "", text)
    return re.sub(r",? please$", "", text)


def parse_clause(text, registry):
    repeat = 1
    match = re.search(r" (twice|\d+ times)$", text)
    if match:
        repeat = 2 if match[1] == "twice" else int(match[1].split()[0])
        text = text[: match.start()]
    match = re.fullmatch(r"(?:is (.+) (?:on|off)|(?:status of|check) (.+))", text)
    if match:
        return Intent("query", selectors(match[1] or match[2], registry))
    leave = re.fullmatch(r"leave (.+) alone and (.+)", text)
    if leave:
        tail = parse_clause(leave[2].replace("everything else", "everything"), registry)
        if tail.include != (Selector("all"),) or tail.exclude:
            raise Unresolved("unsupported_command", kind="reject")
        return Intent(
            tail.action, tail.include, selectors(leave[1], registry), tail.repeat
        )
    parts = re.split(
        r",?\s+(?:except(?: for)?|excluding|apart from|but(?: not)?|other than|that isn't in)(?:\s+|$)",
        text,
        maxsplit=1,
    )
    body = parts[0].strip()
    if len(parts) > 1 and not parts[1].strip():
        raise Unresolved("incomplete_exclusion", kind="reject")
    match = re.fullmatch(r"(?:turn|switch|power) (on|off) (.+)", body)
    if match:
        action, target = match[1], match[2]
    else:
        match = re.fullmatch(r"(?:turn|switch|power|set) (.+?)(?: to)? (on|off)", body)
        if match:
            target, action = match[1], match[2]
        else:
            match = re.fullmatch(
                r"(toggle|kill|shut off|enable|disable|activate|deactivate) (.+)", body
            )
            if match:
                action = {
                    "kill": "off",
                    "shut off": "off",
                    "enable": "on",
                    "disable": "off",
                    "activate": "on",
                    "deactivate": "off",
                }.get(match[1], match[1])
                target = match[2]
            else:
                match = re.fullmatch(r"make sure (.+) (?:is|are) (on|off)", body)
                if match:
                    target, action = match[1], match[2]
                else:
                    match = re.fullmatch(r"(.+?) (on|off)( everywhere)?", body)
                    if not match:
                        raise Unresolved("unsupported_command", kind="reject")
                    target, action = match[1], match[2]
    include = selectors(target, registry)
    inherited = (
        include[0] if len(include) == 1 and include[0].kind == "category" else None
    )
    exclude = ()
    if len(parts) > 1:
        exclusion = parts[1].strip()
        # Preserve literal names before treating commas as list separators.
        if not registry.exact(exclusion) and "," in exclusion:
            items = re.split(r",\s*(?:and\s+)?", exclusion)
            if any(not item.strip() for item in items):
                raise Unresolved("incomplete_exclusion", kind="reject")
            exclusion = " and ".join(items)
        exclude = selectors(exclusion, registry, inherited)
    return Intent(action, include, exclude, repeat)


def parse(message: str, registry: Registry) -> tuple[Intent, ...] | Result:
    if not message.strip() or len(message) > 500:
        return Result("reject", reason="invalid_input")
    text = prepare(message)
    if re.search(r"\b(?:if|unless|when|until)\b", text):
        return Result("reject", reason="unsupported_condition")
    if re.search(r"\b(?:tomorrow|later|tonight)\b|\bin .+ (?:minutes?|hours?)\b", text):
        return Result("reject", reason="unsupported_delay")
    if re.match(r"(?:don't|do not|not|never|i (?:don't|do not) want)\b", text):
        return Result("reject", reason="negated_request")
    if message.rstrip().endswith("?") and not re.match(
        rf"(?:{ACTION_START}|is\b|check\b|status of\b)", text
    ):
        return Result("clarification", reason="ambiguous_question")
    if re.match(r"(?:it's|it is|i wish|i can't|i cannot)\b", text):
        return Result("reject", reason="implicit_request")
    if re.search(r"\bon and off\b|\boff and on\b", text):
        tail = re.split(r"\b(?:on and off|off and on)\b", text, maxsplit=1)[1].strip()
        try:
            result = resolve((Intent("on", selectors(tail, registry)),), registry)
            ids = tuple(sorted({id for step in result.steps for id in step.device_ids}))
        except Unresolved:
            ids = ()
        return Result(
            "clarification", reason="action_binding", candidate_device_ids=ids
        )
    if re.search(r"\bonly\b", text):
        proposed = interpret(re.sub(r"\bonly\s*", "", text), registry)
        ids = tuple(sorted({id for step in proposed.steps for id in step.device_ids}))
        return Result("clarification", reason="only_scope", candidate_device_ids=ids)
    if re.search(r"\b(?:dim|brightness|dimmable)\b|%", text):
        numbers = [float(value) for value in re.findall(r"(-?\d+(?:\.\d+)?)\s*%", text)]
        return Result(
            "reject",
            reason="invalid_parameter"
            if any(n < 0 or n > 100 for n in numbers)
            else "unsupported_capability",
        )
    if re.search(r"\b(?:and|then|but)$", text):
        return Result("reject", reason="incomplete_clause")
    try:
        # Preserve the explicit preservation-clause grammar before splitting
        # ordinary action coordination. Every other connector starts a stage.
        clauses = (
            [text]
            if text.startswith("leave ")
            else re.split(rf",?\s+(?:and then|then|and|but)\s+(?={ACTION_START})", text)
        )
        if len(clauses) > MAX_STEPS:
            return Result("reject", reason="invalid_parameter")
        return tuple(parse_clause(clause, registry) for clause in clauses)
    except (Unresolved, ValueError) as exc:
        return (
            exc.result
            if isinstance(exc, Unresolved)
            else Result("reject", reason="invalid_parameter")
        )


def interpret(message: str, registry: Registry) -> Result:
    parsed = parse(message, registry)
    return parsed if isinstance(parsed, Result) else resolve(parsed, registry)
