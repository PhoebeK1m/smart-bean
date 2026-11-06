import datetime as dt
import json
from zoneinfo import ZoneInfo

import app.integrations.calendar as calendar_module
from app.integrations.calendar import CalendarClient


class FakeExec:
    def __init__(self, payload):
        self._payload = payload

    def execute(self):
        return self._payload


class FakeEvents:
    def __init__(self, items_by_calendar):
        self._items_by_calendar = items_by_calendar

    def list(self, **kwargs):
        return FakeExec(
            {"items": self._items_by_calendar.get(kwargs["calendarId"], [])}
        )


class FakeCalendarList:
    def __init__(self, calendars):
        self._calendars = calendars

    def list(self):
        return FakeExec({"items": self._calendars})


class FakeService:
    def __init__(self, items_by_calendar=None, calendars=None):
        self._items_by_calendar = items_by_calendar or {}
        self._calendars = calendars or []

    def events(self):
        return FakeEvents(self._items_by_calendar)

    def calendarList(self):
        return FakeCalendarList(self._calendars)


def _patch_configured(
    monkeypatch,
    client,
    tmp_path,
    items_by_calendar=None,
    calendars=None,
    raise_on_fetch=False,
):
    monkeypatch.setattr(
        calendar_module, "CALENDAR_PREFS_PATH", tmp_path / "calendar_prefs.json"
    )
    monkeypatch.setattr(client, "_is_configured", lambda: True)
    monkeypatch.setattr(client, "_load_credentials", lambda: object())

    def fake_build(*args, **kwargs):
        if raise_on_fetch:
            raise RuntimeError("calendar API unreachable")
        return FakeService(items_by_calendar, calendars)

    monkeypatch.setattr(calendar_module, "build", fake_build)


def _set_prefs(tmp_path, prefs):
    path = tmp_path / "calendar_prefs.json"
    path.write_text(json.dumps(prefs))


async def test_not_configured_when_credentials_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(
        calendar_module, "GOOGLE_CREDENTIALS_PATH", tmp_path / "no_credentials.json"
    )
    monkeypatch.setattr(
        calendar_module, "GOOGLE_TOKEN_PATH", tmp_path / "no_token.json"
    )

    client = CalendarClient(timezone="America/Chicago")
    result = await client.get_next_event()
    assert result.configured is False
    assert result.event is None


async def test_returns_first_timed_event(tmp_path, monkeypatch):
    # No prefs file written -> defaults to "primary" as the sole events calendar.
    client = CalendarClient(timezone="America/Chicago")
    items = {
        "primary": [
            {
                "id": "e1",
                "summary": "CS Lecture",
                "start": {"dateTime": "2026-11-02T09:00:00-06:00"},
            },
            {
                "id": "e2",
                "summary": "Later Thing",
                "start": {"dateTime": "2026-11-02T15:00:00-06:00"},
            },
        ]
    }
    _patch_configured(monkeypatch, client, tmp_path, items_by_calendar=items)

    result = await client.get_next_event()
    assert result.configured is True
    assert result.available is True
    assert result.event.summary == "CS Lecture"
    assert result.event.all_day is False


async def test_all_day_event_detected(tmp_path, monkeypatch):
    client = CalendarClient(timezone="America/Chicago")
    items = {
        "primary": [
            {"id": "e1", "summary": "Conference", "start": {"date": "2026-11-02"}}
        ]
    }
    _patch_configured(monkeypatch, client, tmp_path, items_by_calendar=items)

    result = await client.get_next_event()
    assert result.event.all_day is True
    assert result.event.start_iso == "2026-11-02"


async def test_no_events_returns_null_event(tmp_path, monkeypatch):
    client = CalendarClient(timezone="America/Chicago")
    _patch_configured(monkeypatch, client, tmp_path, items_by_calendar={"primary": []})

    result = await client.get_next_event()
    assert result.available is True
    assert result.event is None


async def test_fails_open_and_serves_cached_event_on_later_failure(
    tmp_path, monkeypatch
):
    client = CalendarClient(timezone="America/Chicago")
    items = {
        "primary": [
            {
                "id": "e1",
                "summary": "CS Lecture",
                "start": {"dateTime": "2026-11-02T09:00:00-06:00"},
            }
        ]
    }
    _patch_configured(monkeypatch, client, tmp_path, items_by_calendar=items)

    first = await client.get_next_event()
    assert first.available is True

    _patch_configured(
        monkeypatch, client, tmp_path, items_by_calendar=items, raise_on_fetch=True
    )
    second = await client.get_next_event()
    assert second.configured is True
    assert second.available is False
    assert second.event.summary == "CS Lecture"  # served from cache, not dropped


async def test_earlier_event_wins_over_higher_priority_calendar(tmp_path, monkeypatch):
    client = CalendarClient(timezone="America/Chicago")
    _set_prefs(
        tmp_path,
        {
            "calendars": {
                "primary": {"category": "events", "priority": 2},
                "work": {"category": "events", "priority": 1},
            },
            "event_priority_overrides": {},
            "checked_reminders": [],
        },
    )
    items = {
        "primary": [
            {
                "id": "soon",
                "summary": "Soon but low priority",
                "start": {"dateTime": "2026-11-02T09:00:00-06:00"},
            }
        ],
        "work": [
            {
                "id": "later",
                "summary": "Later but high priority",
                "start": {"dateTime": "2026-11-02T15:00:00-06:00"},
            }
        ],
    }
    _patch_configured(monkeypatch, client, tmp_path, items_by_calendar=items)

    result = await client.get_next_event()
    assert result.event.summary == "Soon but low priority"


async def test_event_priority_override_breaks_same_time_tie(tmp_path, monkeypatch):
    client = CalendarClient(timezone="America/Chicago")
    _set_prefs(
        tmp_path,
        {
            "calendars": {
                "primary": {"category": "events", "priority": 1},
                "work": {"category": "events", "priority": 2},
            },
            "event_priority_overrides": {"pinned": 0},
            "checked_reminders": [],
        },
    )
    items = {
        "primary": [
            {
                "id": "normal",
                "summary": "Normal top-priority calendar event",
                "start": {"dateTime": "2026-11-02T09:00:00-06:00"},
            }
        ],
        "work": [
            {
                "id": "pinned",
                "summary": "Pinned event",
                "start": {"dateTime": "2026-11-02T09:00:00-06:00"},
            }
        ],
    }
    _patch_configured(monkeypatch, client, tmp_path, items_by_calendar=items)

    result = await client.get_next_event()
    assert result.event.summary == "Pinned event"


async def test_list_calendars_merges_saved_prefs(tmp_path, monkeypatch):
    client = CalendarClient(timezone="America/Chicago")
    _set_prefs(
        tmp_path,
        {
            "calendars": {"work": {"category": "events", "priority": 3}},
            "event_priority_overrides": {},
            "checked_reminders": [],
        },
    )
    calendars = [{"id": "primary", "summary": "Me"}, {"id": "work", "summary": "Work"}]
    _patch_configured(monkeypatch, client, tmp_path, calendars=calendars)

    result = await client.list_calendars()
    by_id = {c.id: c for c in result}
    assert by_id["primary"].category == "none"
    assert by_id["work"].category == "events"
    assert by_id["work"].priority == 3


async def test_set_calendar_prefs_persists(tmp_path, monkeypatch):
    client = CalendarClient(timezone="America/Chicago")
    monkeypatch.setattr(
        calendar_module, "CALENDAR_PREFS_PATH", tmp_path / "calendar_prefs.json"
    )

    client.set_calendar_prefs(
        [{"calendar_id": "work", "category": "events", "priority": 2}]
    )
    saved = calendar_module.load_calendar_prefs()
    assert saved["calendars"]["work"] == {"category": "events", "priority": 2}

    client.set_calendar_prefs([{"calendar_id": "work", "category": "none"}])
    saved = calendar_module.load_calendar_prefs()
    assert "work" not in saved["calendars"]


async def test_set_event_priority_set_and_clear(tmp_path, monkeypatch):
    client = CalendarClient(timezone="America/Chicago")
    monkeypatch.setattr(
        calendar_module, "CALENDAR_PREFS_PATH", tmp_path / "calendar_prefs.json"
    )

    client.set_event_priority("abc", 0)
    assert calendar_module.load_calendar_prefs()["event_priority_overrides"] == {
        "abc": 0
    }

    client.set_event_priority("abc", None)
    assert calendar_module.load_calendar_prefs()["event_priority_overrides"] == {}


async def test_get_upcoming_events_sorted_with_priority(tmp_path, monkeypatch):
    client = CalendarClient(timezone="America/Chicago")
    _set_prefs(
        tmp_path,
        {
            "calendars": {"primary": {"category": "events", "priority": 1}},
            "event_priority_overrides": {"e2": 0},
            "checked_reminders": [],
        },
    )
    items = {
        "primary": [
            {
                "id": "e1",
                "summary": "First chronologically",
                "start": {"dateTime": "2026-11-02T09:00:00-06:00"},
            },
            {
                "id": "e2",
                "summary": "Second chronologically",
                "start": {"dateTime": "2026-11-02T15:00:00-06:00"},
            },
        ]
    }
    _patch_configured(monkeypatch, client, tmp_path, items_by_calendar=items)

    upcoming = await client.get_upcoming_events()
    assert [e.summary for e in upcoming] == [
        "First chronologically",
        "Second chronologically",
    ]
    assert upcoming[1].priority == 0


async def test_upcoming_events_uses_todays_window(tmp_path, monkeypatch):
    client = CalendarClient(timezone="America/Chicago")
    _set_prefs(
        tmp_path,
        {
            "calendars": {"primary": {"category": "events", "priority": 1}},
            "event_priority_overrides": {},
            "checked_reminders": [],
        },
    )
    captured = {}

    def fake_fetch(self, calendar_id, time_min, time_max, max_results):
        captured["time_min"] = time_min
        captured["time_max"] = time_max
        return []

    monkeypatch.setattr(
        calendar_module, "CALENDAR_PREFS_PATH", tmp_path / "calendar_prefs.json"
    )
    monkeypatch.setattr(client, "_is_configured", lambda: True)
    monkeypatch.setattr(
        calendar_module.CalendarClient, "_fetch_calendar_events_sync", fake_fetch
    )

    await client.get_upcoming_events()

    expected_start, expected_end = client._today_window()
    assert captured["time_min"] == expected_start
    assert captured["time_max"] == expected_end


async def test_reminders_checked_state_and_pruning_of_stale_ids(tmp_path, monkeypatch):
    client = CalendarClient(timezone="America/Chicago")
    _set_prefs(
        tmp_path,
        {
            "calendars": {"todo": {"category": "reminders"}},
            "event_priority_overrides": {},
            "checked_reminders": ["still-there", "long-gone"],
        },
    )
    items = {
        "todo": [
            {
                "id": "still-there",
                "summary": "Water the plants",
                "start": {"date": "2026-11-03"},
            },
            {
                "id": "new-one",
                "summary": "Call dentist",
                "start": {"date": "2026-11-04"},
            },
        ]
    }
    _patch_configured(monkeypatch, client, tmp_path, items_by_calendar=items)

    result = await client.get_reminders()
    assert result.configured is True
    by_id = {r.id: r for r in result.items}
    assert by_id["still-there"].checked is True
    assert by_id["new-one"].checked is False

    saved = calendar_module.load_calendar_prefs()
    assert saved["checked_reminders"] == ["still-there"]  # "long-gone" pruned


async def test_reminders_not_configured_when_no_reminder_calendars(
    tmp_path, monkeypatch
):
    client = CalendarClient(timezone="America/Chicago")
    _patch_configured(monkeypatch, client, tmp_path, items_by_calendar={})
    result = await client.get_reminders()
    assert result.configured is False
    assert result.items == []


def test_today_window_spans_exactly_one_day_in_configured_timezone():
    client = CalendarClient(timezone="America/Chicago")
    start_iso, end_iso = client._today_window()
    start = dt.datetime.fromisoformat(start_iso)
    end = dt.datetime.fromisoformat(end_iso)

    assert (start.hour, start.minute, start.second) == (0, 0, 0)
    assert end - start == dt.timedelta(days=1)

    now_there = dt.datetime.now(ZoneInfo("America/Chicago"))
    assert start.utcoffset() == now_there.utcoffset()
    assert start.date() == now_there.date()


async def test_reminders_fetch_uses_todays_window(tmp_path, monkeypatch):
    client = CalendarClient(timezone="America/Chicago")
    _set_prefs(
        tmp_path,
        {
            "calendars": {"todo": {"category": "reminders"}},
            "event_priority_overrides": {},
            "checked_reminders": [],
        },
    )
    captured = {}

    def fake_fetch(self, calendar_id, time_min, time_max, max_results):
        captured["time_min"] = time_min
        captured["time_max"] = time_max
        return []

    monkeypatch.setattr(
        calendar_module, "CALENDAR_PREFS_PATH", tmp_path / "calendar_prefs.json"
    )
    monkeypatch.setattr(client, "_is_configured", lambda: True)
    monkeypatch.setattr(
        calendar_module.CalendarClient, "_fetch_calendar_events_sync", fake_fetch
    )

    await client.get_reminders()

    expected_start, expected_end = client._today_window()
    assert captured["time_min"] == expected_start
    assert captured["time_max"] == expected_end
