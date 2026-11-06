from fastapi import APIRouter, Request

from app.schemas import (
    CalendarAssignment,
    CalendarListEntry,
    CalendarResponse,
    CheckRequest,
    EventPriorityRequest,
    RemindersResponse,
    UpcomingEvent,
)

router = APIRouter(prefix="/api/calendar", tags=["calendar"])


@router.get("/next", response_model=CalendarResponse)
async def get_next_event(request: Request):
    return await request.app.state.calendar_client.get_next_event()


@router.get("/calendars", response_model=list[CalendarListEntry])
async def list_calendars(request: Request):
    return await request.app.state.calendar_client.list_calendars()


@router.post("/calendars")
async def set_calendar_prefs(assignments: list[CalendarAssignment], request: Request):
    request.app.state.calendar_client.set_calendar_prefs([a.model_dump() for a in assignments])
    return {"ok": True}


@router.get("/upcoming", response_model=list[UpcomingEvent])
async def get_upcoming_events(request: Request):
    return await request.app.state.calendar_client.get_upcoming_events()


@router.post("/events/{event_id}/priority")
async def set_event_priority(event_id: str, payload: EventPriorityRequest, request: Request):
    request.app.state.calendar_client.set_event_priority(event_id, payload.priority)
    return {"ok": True}


@router.get("/reminders", response_model=RemindersResponse)
async def get_reminders(request: Request):
    return await request.app.state.calendar_client.get_reminders()


@router.post("/reminders/{event_id}/check")
async def set_reminder_checked(event_id: str, payload: CheckRequest, request: Request):
    request.app.state.calendar_client.set_checked(event_id, payload.checked)
    return {"ok": True}
