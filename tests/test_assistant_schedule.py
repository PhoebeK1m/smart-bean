import datetime as dt
from unittest.mock import Mock
from zoneinfo import ZoneInfo

from app.assistant.schedule import free_intervals
from app.integrations.calendar import CalendarClient
from app.schemas import ScheduleEvent
from tests.test_calendar import _patch_configured


def moment(hour):
    return dt.datetime(2026, 11, 6, hour, tzinfo=ZoneInfo("America/Chicago"))


def event(start, end, busy=True):
    return ScheduleEvent(
        summary="Event",
        start=start.isoformat(),
        end=end.isoformat(),
        busy=busy,
        all_day=False,
    )


def test_free_time_merges_overlaps_and_ignores_free_events():
    events = [
        event(moment(10), moment(12)),
        event(moment(11), moment(13)),
        event(moment(14), moment(15), busy=False),
    ]
    result = free_intervals(moment(9), moment(17), events, 120)
    assert result == [
        (moment(13).astimezone(dt.timezone.utc), moment(17).astimezone(dt.timezone.utc))
    ]


def test_all_day_busy_event_blocks_day_and_outside_events_do_not():
    assert (
        free_intervals(
            moment(9),
            moment(17),
            [event(moment(0), moment(0) + dt.timedelta(days=1))],
            60,
        )
        == []
    )
    assert free_intervals(
        moment(9),
        moment(17),
        [event(moment(0), moment(8)), event(moment(18), moment(19))],
        60,
    ) == [
        (moment(9).astimezone(dt.timezone.utc), moment(17).astimezone(dt.timezone.utc))
    ]


def test_elapsed_duration_across_daylight_saving_uses_utc():
    tz = ZoneInfo("America/Chicago")
    start = dt.datetime(2026, 11, 1, 0, tzinfo=tz)
    end = dt.datetime(2026, 11, 1, 3, tzinfo=tz)
    assert len(free_intervals(start, end, [], 240)) == 1
    assert free_intervals(start, end, [], 241) == []


async def test_range_reads_all_pages_and_preserves_exclusive_all_day_end(
    tmp_path, monkeypatch
):
    client = CalendarClient(timezone="America/Chicago")
    _patch_configured(monkeypatch, client, tmp_path)
    service = Mock()
    service.events.return_value.list.return_value.execute.side_effect = [
        {
            "items": [
                {
                    "id": "all-day",
                    "summary": "Day",
                    "start": {"date": "2026-11-06"},
                    "end": {"date": "2026-11-07"},
                }
            ],
            "nextPageToken": "page2",
        },
        {
            "items": [
                {
                    "id": "free",
                    "summary": "Optional",
                    "transparency": "transparent",
                    "start": {"dateTime": moment(12).isoformat()},
                    "end": {"dateTime": moment(13).isoformat()},
                },
                {"id": "cancelled", "status": "cancelled"},
            ]
        },
    ]
    monkeypatch.setattr(client, "_service", lambda: service)
    result = await client.get_events_between(
        moment(0), moment(0) + dt.timedelta(days=1)
    )
    assert result.available
    assert len(result.events) == 2
    assert result.events[0].all_day
    assert result.events[0].end == "2026-11-07T06:00:00+00:00"
    assert result.events[1].busy is False
    calls = service.events.return_value.list.call_args_list
    assert len(calls) == 2
    assert calls[1].kwargs["pageToken"] == "page2"


async def test_incomplete_or_invalid_range_is_unavailable(tmp_path, monkeypatch):
    client = CalendarClient(timezone="America/Chicago")
    _patch_configured(
        monkeypatch,
        client,
        tmp_path,
        items_by_calendar={
            "primary": [{"id": "no-end", "start": {"date": "2026-11-06"}}]
        },
    )
    result = await client.get_events_between(
        moment(0), moment(0) + dt.timedelta(days=1)
    )
    assert not result.available
    service = Mock()
    service.events.return_value.list.return_value.execute.return_value = {
        "items": [],
        "nextPageToken": "loop",
    }
    monkeypatch.setattr(client, "_service", lambda: service)
    result = await client.get_events_between(
        moment(0), moment(0) + dt.timedelta(days=1)
    )
    assert not result.available
    assert service.events.return_value.list.call_count == 20
