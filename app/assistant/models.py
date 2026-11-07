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
    "device_state",
    "set_device",
    "set_room",
]


class MessageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    message: str = Field(min_length=1, max_length=500)


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tool: ToolName
    target: str | None = Field(default=None, min_length=1, max_length=200)
    on: bool | None = None
    period: Literal["today", "tomorrow", "this afternoon"] = "today"
    minutes: int = Field(default=60, ge=1, le=480)

    @model_validator(mode="after")
    def validate_arguments(self):
        allowed = {
            "time": set(),
            "location": set(),
            "weather": set(),
            "devices": set(),
            "next_event": {"target"},
            "schedule": {"period"},
            "free_time": {"period", "minutes"},
            "device_state": {"target"},
            "set_device": {"target", "on"},
            "set_room": {"target", "on"},
        }[self.tool]
        if self.model_fields_set - {"tool"} - allowed:
            raise ValueError("Arguments do not match the selected tool")
        if self.tool in {"device_state", "set_device", "set_room"} and not self.target:
            raise ValueError("A configured device or room target is required")
        if self.tool in {"set_device", "set_room"} and self.on is None:
            raise ValueError("An explicit on/off state is required")
        return self


class Choice(BaseModel):
    label: str
    message: str


class AssistantResponse(BaseModel):
    status: Literal["ok", "error", "unsupported", "clarification", "busy"]
    text: str
    tool: ToolName | None = None
    data: dict = Field(default_factory=dict)
    choices: list[Choice] = Field(default_factory=list)
