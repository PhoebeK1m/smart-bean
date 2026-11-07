import asyncio
import datetime as dt
import json
import logging
from zoneinfo import ZoneInfo

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

from app.config import CALENDAR_PREFS_PATH, GOOGLE_CREDENTIALS_PATH, GOOGLE_TOKEN_PATH
from app.schemas import (
    CalendarEvent,
    CalendarListEntry,
    CalendarResponse,
    ReminderItem,
    RemindersResponse,
    ScheduleEvent,
    ScheduleResponse,
    UpcomingEvent,
)

logger = logging.getLogger("bean.integrations.calendar")

SCOPES = ["https://www.googleapis.com/auth/calendar.readonly"]


def _default_prefs() -> dict:
    return {
        "calendars": {"primary": {"category": "events", "priority": 1}},
        "event_priority_overrides": {},
        "checked_reminders": [],
    }


def load_calendar_prefs() -> dict:
    if not CALENDAR_PREFS_PATH.exists():
        return _default_prefs()
    data = json.loads(CALENDAR_PREFS_PATH.read_text())
    data.setdefault("calendars", {})
    data.setdefault("event_priority_overrides", {})
    data.setdefault("checked_reminders", [])
    return data


def save_calendar_prefs(prefs: dict) -> None:
    CALENDAR_PREFS_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = CALENDAR_PREFS_PATH.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(prefs, indent=2))
    tmp_path.replace(CALENDAR_PREFS_PATH)


class CalendarClient:
    """Read-only Google Calendar client across multiple calendars, with a
    local (never-synced-back) preferences store for category/priority/checked
    state. Fails open on next-event/reminders: a failed live refresh serves
    the last good result rather than dropping to empty."""

    def __init__(self, timezone: str):
        self._timezone = timezone
        self._cached_event: CalendarEvent | None = None
        self._has_fetched_event_successfully = False
        self._cached_reminders: list[ReminderItem] = []

    def _is_configured(self) -> bool:
        return GOOGLE_CREDENTIALS_PATH.exists() and GOOGLE_TOKEN_PATH.exists()

    def _load_credentials(self) -> Credentials:
        creds = Credentials.from_authorized_user_file(str(GOOGLE_TOKEN_PATH), SCOPES)
        if creds.expired and creds.refresh_token:
            creds.refresh(Request())
            GOOGLE_TOKEN_PATH.write_text(creds.to_json())
        return creds

    def _service(self):
        return build("calendar", "v3", credentials=self._load_credentials())

    @staticmethod
    def _event_start_iso(item: dict) -> tuple[str, bool]:
        start = item["start"]
        all_day = "date" in start
        return (start.get("dateTime") or start.get("date")), all_day

    def _to_calendar_event(self, item: dict) -> CalendarEvent:
        start_iso, all_day = self._event_start_iso(item)
        return CalendarEvent(
            summary=item.get("summary", "(no title)"),
            start_iso=start_iso,
            all_day=all_day,
        )

    def _event_order_key(self, item: dict, prefs: dict) -> tuple[dt.datetime, int]:
        """Time comes first; priority only breaks ties at the same instant."""
        start_iso, _ = self._event_start_iso(item)
        start = dt.datetime.fromisoformat(start_iso)
        if start.tzinfo is None:
            # All-day dates represent midnight in the configured local timezone.
            start = start.replace(
                tzinfo=ZoneInfo(item["start"].get("timeZone", self._timezone))
            )
        priority = prefs["event_priority_overrides"].get(item["id"])
        if priority is None:
            priority = prefs["calendars"][item["_calendar_id"]].get("priority")
        return start.astimezone(
            dt.timezone.utc
        ), priority if priority is not None else 999

    @staticmethod
    def _events_calendars(prefs: dict) -> list[tuple[str, int]]:
        return [
            (cal_id, entry.get("priority", 999))
            for cal_id, entry in prefs["calendars"].items()
            if entry.get("category") == "events"
        ]

    @staticmethod
    def _reminders_calendars(prefs: dict) -> list[str]:
        return [
            cal_id
            for cal_id, entry in prefs["calendars"].items()
            if entry.get("category") == "reminders"
        ]

    def _today_window(self) -> tuple[str, str]:
        """Start/end of today in Bean's configured timezone — reminders only
        show on the calendar day they're due, not a rolling multi-day window."""
        tz = ZoneInfo(self._timezone)
        start = dt.datetime.now(tz).replace(hour=0, minute=0, second=0, microsecond=0)
        return start.isoformat(), (start + dt.timedelta(days=1)).isoformat()

    # ---------- sync helpers (run via asyncio.to_thread) ----------

    def _list_calendars_sync(self) -> list[dict]:
        result = self._service().calendarList().list().execute()
        return [
            {"id": c["id"], "summary": c.get("summary", c["id"])}
            for c in result.get("items", [])
        ]

    def _fetch_calendar_events_sync(
        self,
        calendar_id: str,
        time_min: str,
        time_max: str | None,
        max_results: int,
        all_pages: bool = False,
    ) -> list[dict]:
        kwargs = dict(
            calendarId=calendar_id,
            timeMin=time_min,
            maxResults=max_results,
            singleEvents=True,
            orderBy="startTime",
        )
        if time_max is not None:
            kwargs["timeMax"] = time_max
        service = self._service()
        items = []
        for _ in range(20 if all_pages else 1):
            page = service.events().list(**kwargs).execute()
            items.extend(page.get("items", []))
            if not all_pages or not page.get("nextPageToken"):
                break
            kwargs["pageToken"] = page["nextPageToken"]
        else:
            raise RuntimeError("Calendar result limit reached; schedule is incomplete")
        for item in items:
            item["_calendar_id"] = calendar_id
        return items

    async def get_events_between(
        self, start: dt.datetime, end: dt.datetime
    ) -> ScheduleResponse:
        """Complete bounded schedule for assistant queries; existing V1 routes are unchanged."""
        if (
            start.tzinfo is None
            or end.tzinfo is None
            or not start < end
            or end - start > dt.timedelta(days=8)
        ):
            raise ValueError("Use an aware calendar interval of at most eight days")
        if not self._is_configured():
            return ScheduleResponse(configured=False, available=False)
        try:
            prefs = load_calendar_prefs()
            calendars = self._events_calendars(prefs)
            if not calendars:
                return ScheduleResponse(configured=False, available=False)
            results = await asyncio.gather(
                *(
                    asyncio.to_thread(
                        self._fetch_calendar_events_sync,
                        cal_id,
                        start.isoformat(),
                        end.isoformat(),
                        250,
                        True,
                    )
                    for cal_id, _ in calendars
                )
            )
            items = [
                item
                for group in results
                for item in group
                if item.get("status") != "cancelled"
            ]
            items.sort(key=lambda item: self._event_order_key(item, prefs))
            events = []
            for item in items:
                if any(
                    a.get("self") and a.get("responseStatus") == "declined"
                    for a in item.get("attendees", [])
                ):
                    continue
                bounds = []
                for key in ("start", "end"):
                    value = item[key]
                    moment = dt.datetime.fromisoformat(
                        value.get("dateTime") or value["date"]
                    )
                    if moment.tzinfo is None:
                        moment = moment.replace(
                            tzinfo=ZoneInfo(value.get("timeZone", self._timezone))
                        )
                    bounds.append(moment.astimezone(dt.timezone.utc))
                if bounds[1] <= bounds[0]:
                    raise ValueError("Invalid calendar interval")
                if bounds[0] >= end or bounds[1] <= start:
                    continue
                events.append(
                    ScheduleEvent(
                        summary=item.get("summary", "(no title)"),
                        start=bounds[0].isoformat(),
                        end=bounds[1].isoformat(),
                        all_day="date" in item["start"],
                        busy=item.get("transparency") != "transparent",
                    )
                )
            return ScheduleResponse(configured=True, available=True, events=events)
        except Exception:
            # Assistant requests must never log calendar contents or credentials.
            logger.warning("assistant calendar range unavailable")
            return ScheduleResponse(configured=True, available=False)

    # ---------- calendar list + prefs ----------

    async def list_calendars(self) -> list[CalendarListEntry]:
        if not self._is_configured():
            return []
        raw = await asyncio.to_thread(self._list_calendars_sync)
        prefs = load_calendar_prefs()
        entries = []
        for cal in raw:
            pref = prefs["calendars"].get(cal["id"], {})
            entries.append(
                CalendarListEntry(
                    id=cal["id"],
                    summary=cal["summary"],
                    category=pref.get("category", "none"),
                    priority=pref.get("priority"),
                )
            )
        return entries

    def set_calendar_prefs(self, assignments: list[dict]) -> None:
        prefs = load_calendar_prefs()
        for a in assignments:
            cal_id = a["calendar_id"]
            category = a.get("category", "none")
            if category == "none":
                prefs["calendars"].pop(cal_id, None)
                continue
            entry = {"category": category}
            if category == "events" and a.get("priority") is not None:
                entry["priority"] = a["priority"]
            prefs["calendars"][cal_id] = entry
        save_calendar_prefs(prefs)

    def set_event_priority(self, event_id: str, priority: int | None) -> None:
        prefs = load_calendar_prefs()
        if priority is None:
            prefs["event_priority_overrides"].pop(event_id, None)
        else:
            prefs["event_priority_overrides"][event_id] = priority
        save_calendar_prefs(prefs)

    def set_checked(self, event_id: str, checked: bool) -> None:
        prefs = load_calendar_prefs()
        checked_set = set(prefs["checked_reminders"])
        if checked:
            checked_set.add(event_id)
        else:
            checked_set.discard(event_id)
        prefs["checked_reminders"] = sorted(checked_set)
        save_calendar_prefs(prefs)

    # ---------- next event ----------

    async def get_next_event(self) -> CalendarResponse:
        if not self._is_configured():
            return CalendarResponse(configured=False, available=False, event=None)

        try:
            prefs = load_calendar_prefs()
            calendars = self._events_calendars(prefs)
            event = None

            if calendars:
                now = dt.datetime.now(dt.timezone.utc).isoformat()
                results = await asyncio.gather(
                    *(
                        asyncio.to_thread(
                            self._fetch_calendar_events_sync, cal_id, now, None, 5
                        )
                        for cal_id, _ in calendars
                    )
                )
                candidates = [item for group in results for item in group]

                if candidates:
                    candidates.sort(key=lambda item: self._event_order_key(item, prefs))
                    event = self._to_calendar_event(candidates[0])

            self._cached_event = event
            self._has_fetched_event_successfully = True
            return CalendarResponse(configured=True, available=True, event=event)
        except Exception:
            logger.warning("calendar refresh failed", exc_info=True)
            return CalendarResponse(
                configured=True,
                available=False,
                event=self._cached_event
                if self._has_fetched_event_successfully
                else None,
            )

    async def get_upcoming_events(self) -> list[UpcomingEvent]:
        """Every event today, across your events-calendars — the whole day
        regardless of current time, not just what's still ahead of now."""
        if not self._is_configured():
            return []
        prefs = load_calendar_prefs()
        calendars = self._events_calendars(prefs)
        if not calendars:
            return []

        time_min, time_max = self._today_window()
        results = await asyncio.gather(
            *(
                asyncio.to_thread(
                    self._fetch_calendar_events_sync, cal_id, time_min, time_max, 50
                )
                for cal_id, _ in calendars
            )
        )
        items = [item for group in results for item in group]
        items.sort(key=lambda item: self._event_order_key(item, prefs))

        overrides = prefs["event_priority_overrides"]
        out = []
        for item in items:
            start_iso, all_day = self._event_start_iso(item)
            out.append(
                UpcomingEvent(
                    id=item["id"],
                    calendar_id=item["_calendar_id"],
                    summary=item.get("summary", "(no title)"),
                    start_iso=start_iso,
                    all_day=all_day,
                    priority=overrides.get(item["id"]),
                )
            )
        return out

    # ---------- reminders ----------

    async def get_reminders(self) -> RemindersResponse:
        if not self._is_configured():
            return RemindersResponse(configured=False, items=[])
        try:
            prefs = load_calendar_prefs()
            cal_ids = self._reminders_calendars(prefs)
            if not cal_ids:
                self._cached_reminders = []
                return RemindersResponse(configured=False, items=[])

            time_min, time_max = self._today_window()

            results = await asyncio.gather(
                *(
                    asyncio.to_thread(
                        self._fetch_calendar_events_sync, cal_id, time_min, time_max, 50
                    )
                    for cal_id in cal_ids
                )
            )
            items = [item for group in results for item in group]
            items.sort(key=lambda item: self._event_start_iso(item)[0])

            checked_ids = set(prefs["checked_reminders"])
            live_ids = {item["id"] for item in items}
            pruned = checked_ids & live_ids
            if pruned != checked_ids:
                prefs["checked_reminders"] = sorted(pruned)
                save_calendar_prefs(prefs)

            reminders = []
            for item in items:
                start_iso, all_day = self._event_start_iso(item)
                reminders.append(
                    ReminderItem(
                        id=item["id"],
                        calendar_id=item["_calendar_id"],
                        summary=item.get("summary", "(no title)"),
                        due_iso=start_iso,
                        all_day=all_day,
                        checked=item["id"] in pruned,
                    )
                )
            self._cached_reminders = reminders
            return RemindersResponse(configured=True, items=reminders)
        except Exception:
            logger.warning("reminders refresh failed", exc_info=True)
            return RemindersResponse(configured=True, items=self._cached_reminders)
