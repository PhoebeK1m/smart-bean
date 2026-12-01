"""Bounded application-owned sequencing over the existing command scheduler.

Stages have barriers even for disjoint devices. Other clients may interleave
between stages. No physical rollback or whole-plan transaction is implied.
"""

import asyncio
from collections import OrderedDict
from uuid import uuid4

from pydantic import BaseModel, Field

from app.assistant.interpretation import MAX_STEPS, Step
from app.devices.scheduler import (
    CommandRecord,
    QueueFull,
    SchedulerClosed,
    Status,
    command_source,
)


class PlanRecord(BaseModel):
    id: str
    source: str
    status: Status = "running"
    step_count: int
    commands: list[CommandRecord] = Field(default_factory=list)
    cancellation_requested: bool = False
    error: str | None = None


class PlanHandle:
    def __init__(self, record, first):
        self.record = record
        self.current = first
        self.done = asyncio.get_running_loop().create_future()

    @property
    def id(self):
        return self.record.id

    def snapshot(self):
        snapshot = self.record.model_copy(deep=True)
        if self.current is not None:
            snapshot.commands[-1] = self.current.snapshot()
        return snapshot

    async def wait(self):
        await asyncio.shield(self.done)
        return self.snapshot()


class PlanRunner:
    def __init__(self, manager, capacity=256, history_limit=1024):
        self.manager = manager
        self.capacity = capacity
        self.history_limit = history_limit
        self.active = {}
        self.history = OrderedDict()
        self.tasks = set()
        self.closed = False

    def _submit_step(self, step, token):
        if self.manager.registry_token() != token:
            raise ValueError("registry_changed")
        return self.manager.submit_command(
            list(step.device_ids),
            step.action,
            room_toggle=step.toggle_mode == "group",
            registry_token=token,
        )

    def submit(self, steps: tuple[Step, ...], token):
        if self.closed:
            raise SchedulerClosed("Plan runner closed")
        if len(self.active) >= self.capacity:
            raise QueueFull("Plan capacity reached")
        if not 1 <= len(steps) <= MAX_STEPS:
            raise ValueError("Invalid plan length")
        known = set(self.manager.registry_snapshot().by_id)
        for step in steps:
            if (
                step.action not in {"on", "off", "toggle"}
                or not step.device_ids
                or len(set(step.device_ids)) != len(step.device_ids)
                or not set(step.device_ids) <= known
                or not set(step.excluded_device_ids) <= known
                or set(step.device_ids) & set(step.excluded_device_ids)
                or (
                    step.action == "toggle"
                    and step.toggle_mode not in {"group", "individual"}
                )
                or (step.action != "toggle" and step.toggle_mode is not None)
            ):
                raise ValueError("Invalid plan step")
        registry = self.manager.registry_snapshot()
        if any(
            "switch" not in registry.by_id[id].capabilities
            for step in steps
            for id in step.device_ids
        ):
            raise ValueError("Unsupported capability")
        # First-stage acceptance is synchronous so its ordering relative to
        # other clients remains the scheduler's established acceptance order.
        first = self._submit_step(steps[0], token)
        record = PlanRecord(
            id=uuid4().hex,
            source=command_source.get(),
            step_count=len(steps),
            commands=[first.snapshot()],
        )
        handle = PlanHandle(record, first)
        self.active[handle.id] = handle
        task = asyncio.create_task(self._run(handle, steps, token))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return handle

    async def _run(self, handle, steps, token):
        record = handle.record
        try:
            for index in range(len(steps)):
                child = await handle.current.wait()
                record.commands[-1] = child
                handle.current = None
                if record.cancellation_requested:
                    record.status = "cancelled"
                    break
                if child.status != "completed":
                    record.status, record.error = "failed", "stage_failed"
                    break
                if index + 1 < len(steps):
                    handle.current = self._submit_step(steps[index + 1], token)
                    record.commands.append(handle.current.snapshot())
            else:
                record.status = "completed"
        except (QueueFull, SchedulerClosed, KeyError, ValueError) as exc:
            record.status = "failed"
            record.error = (
                "registry_changed"
                if isinstance(exc, (KeyError, ValueError))
                else "stage_not_accepted"
            )
        except Exception:
            record.status, record.error = "failed", "execution_failed"
        finally:
            self.active.pop(handle.id, None)
            self.history[handle.id] = handle.snapshot()
            while len(self.history) > self.history_limit:
                self.history.popitem(last=False)
            if not handle.done.done():
                handle.done.set_result(None)

    def get(self, id):
        if id in self.active:
            return self.active[id].snapshot()
        record = self.history.get(id)
        return record.model_copy(deep=True) if record else None

    def cancel(self, id):
        handle = self.active.get(id)
        if handle is None:
            return False
        handle.record.cancellation_requested = True
        if handle.current is not None:
            self.manager.scheduler.cancel(handle.current.id)
        return True

    async def close(self):
        self.closed = True
        for id in list(self.active):
            self.cancel(id)
        await asyncio.gather(*tuple(self.tasks))
