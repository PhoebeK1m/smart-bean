import pytest

from app.integrations.calendar import CalendarClient
from tests.test_calendar import _patch_configured, _set_prefs


def event(id, start):
    return {"id": id, "summary": id, "start": start}


@pytest.mark.parametrize(
    "higher",
    [
        [],
        [event("tomorrow", {"dateTime": "2026-11-03T09:00:00-06:00"})],
    ],
)
async def test_calendar_two_still_wins_when_calendar_one_has_nothing_today(
    tmp_path, monkeypatch, higher
):
    client = CalendarClient(timezone="America/Chicago")
    _set_prefs(
        tmp_path,
        {
            "calendars": {
                "calendar1": {"category": "events", "priority": 1},
                "calendar2": {"category": "events", "priority": 2},
            },
        },
    )
    _patch_configured(
        monkeypatch,
        client,
        tmp_path,
        items_by_calendar={
            "calendar1": higher,
            "calendar2": [event("today", {"dateTime": "2026-11-02T15:00:00-06:00"})],
        },
    )
    result = await client.get_next_event()
    assert result.available
    assert result.event.summary == "today"


@pytest.mark.parametrize(
    "first_start,second_start,overrides,expected",
    [
        (
            {"dateTime": "2026-11-02T09:00:00-06:00"},
            {"dateTime": "2026-11-02T09:00:00-06:00"},
            {},
            ["second", "first"],
        ),
        (
            {"dateTime": "2026-11-02T15:00:00Z"},
            {"dateTime": "2026-11-02T09:00:00-06:00"},
            {},
            ["second", "first"],
        ),
        (
            {"dateTime": "2026-11-02T14:00:00Z"},
            {"dateTime": "2026-11-02T09:00:00-06:00"},
            {},
            ["first", "second"],
        ),
        (
            {"dateTime": "2026-11-02T09:00:00-06:00"},
            {"dateTime": "2026-11-02T15:00:00-06:00"},
            {"second": 0},
            ["first", "second"],
        ),
        ({"date": "2026-11-02"}, {"date": "2026-11-02"}, {}, ["second", "first"]),
        (
            {"date": "2026-11-02"},
            {"dateTime": "2026-11-02T05:00:00Z"},
            {},
            ["second", "first"],
        ),
    ],
)
async def test_time_then_priority_order_for_next_and_daily_list(
    tmp_path, monkeypatch, first_start, second_start, overrides, expected
):
    client = CalendarClient(timezone="America/Chicago")
    _set_prefs(
        tmp_path,
        {
            "calendars": {
                "calendar2": {"category": "events", "priority": 2},
                "calendar1": {"category": "events", "priority": 1},
            },
            "event_priority_overrides": overrides,
        },
    )
    _patch_configured(
        monkeypatch,
        client,
        tmp_path,
        items_by_calendar={
            "calendar2": [event("first", first_start)],
            "calendar1": [event("second", second_start)],
        },
    )
    result = await client.get_next_event()
    assert result.available
    assert result.event.summary == expected[0]
    daily = await client.get_upcoming_events()
    assert [item.id for item in daily] == expected


async def test_daily_list_includes_calendar_two_when_calendar_one_empty(
    tmp_path, monkeypatch
):
    client = CalendarClient(timezone="America/Chicago")
    _set_prefs(
        tmp_path,
        {
            "calendars": {
                "calendar1": {"category": "events", "priority": 1},
                "calendar2": {"category": "events", "priority": 2},
            }
        },
    )
    _patch_configured(
        monkeypatch,
        client,
        tmp_path,
        items_by_calendar={
            "calendar1": [],
            "calendar2": [event("today", {"dateTime": "2026-11-02T15:00:00-06:00"})],
        },
    )
    daily = await client.get_upcoming_events()
    assert [item.id for item in daily] == ["today"]
