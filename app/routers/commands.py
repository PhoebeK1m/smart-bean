"""Structured command submission, observation, and explicit cancellation."""

from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.devices.scheduler import CommandRecord, QueueFull, SchedulerClosed
from app.devices.plans import PlanRecord

router = APIRouter(prefix="/api/commands", tags=["commands"])


class SubmitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    device_ids: list[str] | None = Field(default=None, min_length=1, max_length=256)
    room: str | None = Field(default=None, min_length=1)
    action: Literal["on", "off", "toggle"]

    @model_validator(mode="after")
    def one_target(self):
        if (self.device_ids is None) == (self.room is None):
            raise ValueError("Specify device_ids or room")
        return self


def accept_command(manager, ids, action, *, room_toggle=False, coalesce_pending=False):
    if not ids:
        raise HTTPException(404, "No devices in target")
    try:
        return manager.submit_command(
            ids, action, room_toggle=room_toggle, coalesce_pending=coalesce_pending
        )
    except KeyError:
        raise HTTPException(404, "Device not found") from None
    except QueueFull:
        raise HTTPException(
            429, "Command queue is full; request was not accepted"
        ) from None
    except SchedulerClosed:
        raise HTTPException(503, "Command scheduler is stopping") from None


@router.post("", response_model=CommandRecord, status_code=202)
async def submit(payload: SubmitRequest, request: Request):
    manager = request.app.state.device_manager
    ids = (
        manager.room_device_ids(payload.room)
        if payload.room is not None
        else payload.device_ids
    )
    return accept_command(
        manager,
        ids,
        payload.action,
        room_toggle=payload.room is not None,
        coalesce_pending=True,
    ).snapshot()


@router.get("/{command_id}", response_model=CommandRecord)
async def get(command_id: str, request: Request):
    record = request.app.state.device_manager.scheduler.get(command_id)
    if record is None:
        raise HTTPException(404, "Command not found or history expired")
    return record


@router.get("/plans/{plan_id}", response_model=PlanRecord)
async def get_plan(plan_id: str, request: Request):
    record = request.app.state.device_manager.plans.get(plan_id)
    if record is None:
        raise HTTPException(404, "Plan not found or history expired")
    return record


@router.delete("/plans/{plan_id}", response_model=PlanRecord, status_code=202)
async def cancel_plan(plan_id: str, request: Request):
    plans = request.app.state.device_manager.plans
    if plans.get(plan_id) is None:
        raise HTTPException(404, "Plan not found or history expired")
    plans.cancel(plan_id)
    return plans.get(plan_id)


@router.delete("/{command_id}", response_model=CommandRecord, status_code=202)
async def cancel(command_id: str, request: Request):
    scheduler = request.app.state.device_manager.scheduler
    if scheduler.get(command_id) is None:
        raise HTTPException(404, "Command not found or history expired")
    scheduler.cancel(command_id)
    return scheduler.get(command_id)
