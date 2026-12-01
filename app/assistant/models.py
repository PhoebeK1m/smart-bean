from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

ToolName = Literal[
    "time",
    "location",
    "weather",
    "next_event",
    "schedule",
    "free_time",
    "devices",
    "offline_devices",
    "device_state",
    "set_device",
    "set_room",
    "toggle_room",
    "set_all",
]

Period = Literal[
    "today",
    "tomorrow",
    "this afternoon",
    "tonight",
    "day after tomorrow",
    "week",
    "this week",
    "next week",
    "this weekend",
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
]


class MessageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    message: str = Field(min_length=1, max_length=500)


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tool: ToolName
    target: str | None = Field(default=None, min_length=1, max_length=200)
    on: bool | None = None
    exclude: str | None = Field(default=None, min_length=1, max_length=200)
    period: Period = "today"
    minutes: int = Field(default=60, ge=1, le=480)

    @model_validator(mode="after")
    def validate_arguments(self):
        allowed = {
            "time": set(),
            "location": set(),
            "weather": {"period"},
            "devices": set(),
            "offline_devices": set(),
            "next_event": {"target"},
            "schedule": {"period"},
            "free_time": {"period", "minutes"},
            "device_state": {"target"},
            "set_device": {"target", "on"},
            "set_room": {"target", "on"},
            "toggle_room": {"target"},
            "set_all": {"on", "exclude"},
        }[self.tool]
        if self.model_fields_set - {"tool"} - allowed:
            raise ValueError("Arguments do not match the selected tool")
        if self.period == "week" and self.tool != "weather":
            raise ValueError("Week is only supported for weather")
        if self.tool == "weather" and self.period not in {"today", "tomorrow", "week"}:
            raise ValueError("Weather supports today, tomorrow, or week")
        if self.tool == "free_time" and self.period in {
            "this week",
            "next week",
            "this weekend",
        }:
            raise ValueError("Free time requires a single-day window")
        if (
            self.tool in {"device_state", "set_device", "set_room", "toggle_room"}
            and not self.target
        ):
            raise ValueError("A configured device or room target is required")
        if self.tool in {"set_device", "set_room", "set_all"} and self.on is None:
            raise ValueError("An explicit on/off state is required")
        if self.exclude is not None and self.on is not False:
            raise ValueError("Exceptions require an explicit OFF command")
        return self


class Choice(BaseModel):
    label: str
    message: str


class AssistantResponse(BaseModel):
    status: Literal["ok", "error", "unsupported", "clarification", "busy"]
    text: str
    tool: ToolName | Literal["command_plan"] | None = None
    data: dict = Field(default_factory=dict)
    choices: list[Choice] = Field(default_factory=list)
