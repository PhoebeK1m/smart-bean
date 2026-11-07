"""Timezone-aware interval arithmetic, independent of language generation."""

import datetime as dt

from app.schemas import ScheduleEvent


def free_intervals(
    start: dt.datetime, end: dt.datetime, events: list[ScheduleEvent], minutes: int
) -> list[tuple[dt.datetime, dt.datetime]]:
    start, end = start.astimezone(dt.timezone.utc), end.astimezone(dt.timezone.utc)
    busy = sorted(
        (
            max(
                start,
                dt.datetime.fromisoformat(event.start).astimezone(dt.timezone.utc),
            ),
            min(end, dt.datetime.fromisoformat(event.end).astimezone(dt.timezone.utc)),
        )
        for event in events
        if event.busy
    )
    free = []
    cursor = start
    minimum = dt.timedelta(minutes=minutes)
    for left, right in busy:
        if right <= cursor or left >= end:
            continue
        if left - cursor >= minimum:
            free.append((cursor, left))
        cursor = max(cursor, right)
    if end - cursor >= minimum:
        free.append((cursor, end))
    return free
