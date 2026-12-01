"""Small explicit grammar: unsupported requests never execute a fallback action."""

import re

from pydantic import ValidationError

from app.assistant.models import Command

DAY = r"today|tomorrow|this afternoon|tonight|day after tomorrow|monday|tuesday|wednesday|thursday|friday|saturday|sunday"
SCHEDULE_PERIOD = rf"{DAY}|this week|next week|this weekend"
ALL_DEVICES = r"(?:(?:all|all the|the|my|all my) )?(?:lights|devices)|everything"


def normalize(text: str) -> str:
    return " ".join(text.casefold().replace("’", "'").split())


def power_command(target: str, on: bool) -> Command:
    exception = re.fullmatch(rf"(?:{ALL_DEVICES}) except (.+)", target)
    if exception and not on:
        return Command(tool="set_all", on=False, exclude=exception[1])
    if re.fullmatch(ALL_DEVICES, target):
        return Command(tool="set_all", on=on)
    # Explicit room forms; never infer a room from part of a device name.
    room = re.fullmatch(
        r"(?:all (?:the )?|the )?(?:devices|lights) in (?:the )?(.+)", target
    ) or re.fullmatch(r"(?:the )?room (.+)", target)
    if not room:
        room = re.fullmatch(r"(?:all (?:the )?|the )?(.+?) (?:lights|devices)", target)
    return Command(
        tool="set_room" if room else "set_device",
        on=on,
        target=room[1] if room else target,
    )


def parse_message(message: str) -> Command | None:
    text = normalize(message).rstrip(".!?")
    text = re.sub(r"^(?:(?:hey bean[, ]+|please |(?:can|could|would) you ))+", "", text)
    text = re.sub(r",? please$", "", text)
    forecast = re.fullmatch(
        r"(?:what(?:'s| is| will)? (?:the )?)?(?:weather|forecast|temperature)(?: be)?(?: like)?(?: for)? (tomorrow|this week|the week|the whole week|week|next seven days|next 7 days)",
        text,
    )
    if not forecast:
        forecast = re.fullmatch(
            r"(?:what(?:'s| is) )?(tomorrow)(?:'s|s)? (?:weather|forecast|temperature)(?: like)?",
            text,
        )
    if forecast:
        return Command(
            tool="weather", period="tomorrow" if forecast[1] == "tomorrow" else "week"
        )
    if re.fullmatch(
        r"(?:time|date|what time is it|what(?:'s| is) (?:the )?(?:time|date))(?: now)?",
        text,
    ):
        return Command(tool="time")
    if text in {
        "location",
        "where am i",
        "where are we",
        "what's my location",
        "what is my location",
    }:
        return Command(tool="location")
    if re.fullmatch(
        r"(?:weather|forecast|temperature|what(?:'s| is) (?:the )?(?:weather|temperature)(?: like)?)(?: (?:today|now|outside))?",
        text,
    ):
        return Command(tool="weather")
    if text in {
        "devices",
        "list devices",
        "show devices",
        "what devices do i have",
        "list my devices",
    }:
        return Command(tool="devices")
    if text in {
        "which devices are offline",
        "what devices are offline",
        "list offline devices",
        "show offline devices",
    }:
        return Command(tool="offline_devices")
    toggle = re.fullmatch(r"toggle (.+)", text)
    if toggle:
        target = power_command(toggle[1], True)
        return (
            Command(tool="toggle_room", target=target.target)
            if target.tool == "set_room"
            else None
        )
    action = re.fullmatch(r"(?:turn|switch|power) (on|off) (.+)", text)
    if action:
        return power_command(action[2], action[1] == "on")
    action = re.fullmatch(r"(?:turn|switch|power|set) (.+?)(?: to)? (on|off)", text)
    if action:
        return power_command(action[1], action[2] == "on")
    action = re.fullmatch(r"(enable|disable|activate|deactivate) (.+)", text)
    if action:
        return power_command(action[2], action[1] in {"enable", "activate"})
    action = re.fullmatch(r"(?:lights|devices) (on|off)", text)
    if action:
        return Command(tool="set_all", on=action[1] == "on")
    state = re.fullmatch(r"(?:is (.+) (?:on|off)|(?:status of|check) (.+))", text)
    if state:
        return Command(tool="device_state", target=state[1] or state[2])
    next_event = re.fullmatch(
        r"(?:next|what(?:'s| is) (?:my |the )?next|when is my next|how long until my next|how much time do i have before my next) (event|meeting|class|appointment)",
        text,
    )
    if next_event:
        return Command(
            tool="next_event",
            **({"target": next_event[1]} if next_event[1] != "event" else {}),
        )
    if text in {"what's next", "what is next", "what's coming up", "what is coming up"}:
        return Command(tool="next_event")
    schedule = re.fullmatch(
        rf"(?:schedule|calendar|events|my (?:schedule|calendar|events)|(?:show|check) (?:my )?(?:schedule|calendar|events)|what do i have|what(?:'s| is) (?:on )?my (?:schedule|calendar)(?: like)?|what(?:'s| is) happening|what am i doing|do i have (?:anything|any events)|am i busy)(?: (?:for|on))?(?: ({SCHEDULE_PERIOD}))?",
        text,
    )
    if schedule:
        return Command(tool="schedule", period=schedule[1] or "today")
    schedule = re.fullmatch(
        rf"({SCHEDULE_PERIOD})(?:'s)? (?:schedule|calendar|events)", text
    )
    if schedule:
        return Command(tool="schedule", period=schedule[1])
    free = re.fullmatch(
        rf"(?:when am i free|when do i have free time|find free time)(?: (?:on|for))?(?: ({DAY}))?",
        text,
    )
    if free:
        return Command(tool="free_time", period=free[1] or "today")
    free = re.fullmatch(
        rf"(?:find|do i have|when can i study for) (\d+|a|an|one|two|three|four) (minutes?|hours?)(?: free)?(?: to study)?(?: (?:on|for))?(?: ({DAY}))?",
        text,
    )
    if free:
        amount = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4}.get(
            free[1]
        )
        if amount is None:
            amount = int(free[1])
        try:
            return Command(
                tool="free_time",
                minutes=amount * (60 if free[2].startswith("hour") else 1),
                period=free[3] or "today",
            )
        except ValidationError:
            return None
    return None
