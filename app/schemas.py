from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

DeviceCategory = Literal["light", "fan", "plug", "other"]
LightSubtype = Literal["lamp", "ceiling", "strip", "wall"]


class Classification(BaseModel):
    category: DeviceCategory | None = None
    subtype: LightSubtype | None = None

    @model_validator(mode="after")
    def light_subtype(self):
        if self.subtype is not None and self.category != "light":
            raise ValueError("A light subtype requires category light")
        return self


class DeviceState(Classification):
    id: str
    name: str
    type: Literal["mock", "tuya"]
    capabilities: list[str]
    room: str | None = None
    online: bool
    on: bool | None = None
    error: str | None = None
    revision: int = 0
    epoch: str = ""


class DeviceCreateRequest(Classification):
    name: str
    type: Literal["mock", "tuya"]
    room: str | None = None
    capabilities: list[str] = ["switch"]

    # mock-only
    initial_on: bool = False
    simulate_offline: bool = False

    # Tuya LAN details; the key itself stays in the encrypted secrets file.
    dev_id: str | None = None
    address: str | None = None
    local_key_env: str | None = Field(
        default=None, pattern=r"^BEAN_TUYA_KEY_[A-Z0-9_]+$"
    )
    version: Literal[3.1, 3.2, 3.3, 3.4, 3.5] = 3.3
    switch_dps: int = Field(default=1, ge=1, le=255)


class DeviceConfigResponse(DeviceCreateRequest):
    """Editable configuration only; never return arbitrary stored fields."""

    id: str


DeviceText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class DeviceUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: DeviceText | None = None
    room: str | None = None
    category: DeviceCategory | None = None
    subtype: LightSubtype | None = None
    dev_id: DeviceText | None = None
    address: DeviceText | None = None
    local_key_env: str | None = Field(
        default=None, pattern=r"^BEAN_TUYA_KEY_[A-Z0-9_]+$"
    )
    version: Literal[3.1, 3.2, 3.3, 3.4, 3.5] | None = None
    switch_dps: int | None = Field(default=None, ge=1, le=255)

    @model_validator(mode="after")
    def reject_null_required_fields(self):
        for field in self.model_fields_set - {"room", "category", "subtype"}:
            if getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


class WeatherResponse(BaseModel):
    available: bool
    temperature: float | None = None
    unit: Literal["F", "C"] | None = None
    condition: str | None = None
    is_day: bool | None = None
    high: float | None = None
    low: float | None = None


class ForecastDay(BaseModel):
    date: str
    condition: str
    high: float
    low: float
    rain_chance: float = Field(ge=0, le=100)


class ForecastResponse(BaseModel):
    available: bool
    unit: Literal["F", "C"] | None = None
    days: list[ForecastDay] = Field(default_factory=list)


class CalendarEvent(BaseModel):
    summary: str
    start_iso: str
    all_day: bool


class CalendarResponse(BaseModel):
    configured: bool
    available: bool
    event: CalendarEvent | None = None


class CalendarListEntry(BaseModel):
    id: str
    summary: str
    category: Literal["none", "events", "reminders"] = "none"
    priority: int | None = None


class CalendarAssignment(BaseModel):
    calendar_id: str
    category: Literal["none", "events", "reminders"]
    priority: int | None = None


class ReminderItem(BaseModel):
    id: str
    calendar_id: str
    summary: str
    due_iso: str
    all_day: bool
    checked: bool


class RemindersResponse(BaseModel):
    configured: bool
    items: list[ReminderItem]


class CheckRequest(BaseModel):
    checked: bool


class UpcomingEvent(BaseModel):
    id: str
    calendar_id: str
    summary: str
    start_iso: str
    all_day: bool
    priority: int | None = None


class ScheduleEvent(BaseModel):
    summary: str
    start: str
    end: str
    all_day: bool
    busy: bool


class ScheduleResponse(BaseModel):
    configured: bool
    available: bool
    events: list[ScheduleEvent] = Field(default_factory=list)


class EventPriorityRequest(BaseModel):
    priority: int | None = None


class MetaResponse(BaseModel):
    location: str
    timezone: str
    units: Literal["fahrenheit", "celsius"]
    now_iso: str


class StatusResponse(BaseModel):
    time: Literal["ok"]
    devices: Literal["ok", "degraded", "no_devices"]
    weather: Literal["ok", "unavailable"]
    calendar: Literal["ok", "unavailable", "not_configured"]
