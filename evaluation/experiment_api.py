"""Simulator-only routes. No endpoints here are mounted by app.main."""

import asyncio
from time import monotonic
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.devices.scheduler import QueueFull
from app.routers.assistant import require_same_origin
from app.routers.commands import SubmitRequest
from evaluation.strategies import StrategyLab

router = APIRouter(prefix="/api/experiments", tags=["simulation experiments"])


class StrategySettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    strategy: Literal["baseline", "fresh", "desired", "coalesce"]
    window_ms: Literal[0, 25, 50, 100] = 0


class DeviceSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    online: bool | None = None
    read_ms: int | None = Field(default=None, ge=0, le=5000)
    write_ms: int | None = Field(default=None, ge=0, le=5000)
    confirm_ms: int | None = Field(default=None, ge=0, le=5000)
    fail_writes: int | None = Field(default=None, ge=0, le=100)
    fail_after_write: int | None = Field(default=None, ge=0, le=100)
    stale_reads: int | None = Field(default=None, ge=0, le=100)

    @model_validator(mode="after")
    def non_null_settings(self):
        if any(getattr(self, name) is None for name in self.model_fields_set):
            raise ValueError("Settings cannot be null")
        return self


class ExternalChange(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    on: bool


class ExperimentSession:
    def __init__(self):
        self.lab = None
        self.reconfiguring = False
        self.lock = asyncio.Lock()

    async def reset(self, strategy, window_ms):
        if self.reconfiguring or (
            self.lab and (self.lab._active or self.lab._observing)
        ):
            raise HTTPException(
                409,
                "Wait for commands and observations to settle before resetting.",
            )
        async with self.lock:
            self.reconfiguring = True
            replacement = StrategyLab(strategy, window_ms)
            try:
                await replacement.initialize()
                if self.lab:
                    await self.lab.close()
                self.lab = replacement
            except BaseException:
                await replacement.close()
                raise
            finally:
                self.reconfiguring = False


def session(request):
    return request.app.state.experiments


def current(request):
    value = session(request)
    if value.reconfiguring or value.lab is None:
        raise HTTPException(409, "Experiment is resetting; retry after it finishes.")
    return value.lab


@router.get("/state")
async def state(request: Request):
    return current(request).snapshot()


@router.post("/reset")
async def reset(payload: StrategySettings, request: Request):
    require_same_origin(request)
    await session(request).reset(payload.strategy, payload.window_ms)
    return current(request).snapshot()


@router.post("/commands", status_code=202)
async def submit(payload: SubmitRequest, request: Request):
    began = monotonic()
    require_same_origin(request)
    lab = current(request)
    ids = (
        lab.manager.room_device_ids(payload.room)
        if payload.room is not None
        else payload.device_ids
    )
    try:
        return lab.submit(
            ids,
            payload.action,
            room_toggle=payload.room is not None,
            source=request.headers.get("X-Bean-Client", "API")[:40],
            received_at=began,
        )
    except QueueFull:
        raise HTTPException(
            429, "Capacity exhausted; request was not accepted"
        ) from None
    except ValueError as error:
        raise HTTPException(400, str(error)) from None


@router.patch("/devices/{id}")
async def configure(id: str, payload: DeviceSettings, request: Request):
    require_same_origin(request)
    lab = current(request)
    if id not in lab.devices:
        raise HTTPException(404, "Device not found")
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(lab.devices[id], key, value)
    return lab.snapshot()


@router.post("/devices/{id}/external")
async def external(id: str, payload: ExternalChange, request: Request):
    require_same_origin(request)
    lab = current(request)
    if id not in lab.devices:
        raise HTTPException(404, "Device not found")
    lab.devices[id].external_change(payload.on)
    return lab.snapshot()


@router.post("/observe")
async def observe(request: Request):
    require_same_origin(request)
    lab = current(request)
    await lab.observe()
    return lab.snapshot()


@router.post("/reconcile", status_code=202)
async def reconcile(request: Request):
    require_same_origin(request)
    try:
        return current(request).reconcile(
            request.headers.get("X-Bean-Client", "API")[:40]
        )
    except ValueError as error:
        raise HTTPException(400, str(error)) from None
    except QueueFull:
        raise HTTPException(
            429, "Capacity exhausted; reconciliation was not accepted"
        ) from None
