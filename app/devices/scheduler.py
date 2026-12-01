"""Bounded, single-event-loop command ordering over overlapping device sets."""

import asyncio
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Iterable
from contextvars import ContextVar
from dataclasses import dataclass, field
from time import monotonic
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field

from app.schemas import DeviceState

Status = Literal["queued", "running", "completed", "failed", "cancelled", "superseded"]
command_source: ContextVar[str] = ContextVar(
    "command_source", default="API / dashboard"
)


class DeviceOutcome(BaseModel):
    device_id: str
    status: Status = "queued"
    state: DeviceState | None = None
    error: str | None = None
    attempted: bool = False
    uncertain: bool = False


class CommandRecord(BaseModel):
    id: str
    sequence: int
    action: str
    device_ids: list[str]
    source: str = "API / dashboard"
    # Monotonic seconds within this backend process, never browser timestamps.
    accepted_at: float = Field(default_factory=monotonic)
    started_at: float | None = None
    finished_at: float | None = None
    status: Status = "queued"
    error: str | None = None
    cancellation_requested: bool = False
    superseded_by: str | None = None
    results: list[DeviceOutcome] = Field(default_factory=list)


class QueueFull(Exception):
    pass


class SchedulerClosed(Exception):
    pass


@dataclass
class CommandHandle:
    """Waiting is detachable; only scheduler.cancel() requests cancellation."""

    _record: CommandRecord
    _done: asyncio.Future
    _cancel: asyncio.Event = field(default_factory=asyncio.Event)
    _coalesce_pending: bool = False

    @property
    def id(self) -> str:
        return self._record.id

    def snapshot(self) -> CommandRecord:
        return self._record.model_copy(deep=True)

    async def wait(self) -> CommandRecord:
        await asyncio.shield(self._done)
        return self.snapshot()


Operation = Callable[[CommandRecord], Awaitable[None]]


class CommandScheduler:
    def __init__(
        self, capacity: int = 256, timeout: float = 30, history_limit: int = 1024
    ):
        if capacity < 1 or timeout <= 0 or history_limit < 1:
            raise ValueError("Scheduler limits must be positive")
        self.capacity = capacity
        self.timeout = timeout
        self.history_limit = history_limit
        self._sequence = 0
        self._closed = False
        self._active: dict[str, CommandHandle] = {}
        self._history: OrderedDict[str, CommandRecord] = OrderedDict()
        self._tails: dict[str, asyncio.Future] = {}
        self._tasks: set[asyncio.Task] = set()

    def submit(
        self,
        device_ids: Iterable[str],
        action: str,
        operation: Operation,
        *,
        coalesce_pending: bool = False,
    ) -> CommandHandle:
        """Acceptance has no await: capacity, sequence, and all dependencies commit together."""
        targets = sorted(set(device_ids))
        if not targets:
            raise ValueError("A command needs at least one device")
        if self._closed:
            raise SchedulerClosed
        if len(self._active) >= self.capacity:
            raise QueueFull
        self._sequence += 1
        record = CommandRecord(
            id=uuid4().hex,
            sequence=self._sequence,
            action=action,
            device_ids=targets,
            source=command_source.get(),
            results=[DeviceOutcome(device_id=id) for id in targets],
        )
        handle = CommandHandle(record, asyncio.get_running_loop().create_future())
        handle._coalesce_pending = coalesce_pending and action in {"on", "off"}
        dependencies = tuple({self._tails[id] for id in targets if id in self._tails})
        if handle._coalesce_pending and len(dependencies) == 1:
            # Replace only the immediate predecessor on every target. Partial
            # group overlaps and intervening toggles/plan steps are barriers.
            predecessor = next(
                (h for h in self._active.values() if h._done is dependencies[0]),
                None,
            )
            if (
                predecessor is not None
                and predecessor._coalesce_pending
                and predecessor._record.device_ids == targets
                and predecessor._record.status == "queued"
                and not predecessor._cancel.is_set()
            ):
                predecessor._record.superseded_by = handle.id
        for id in targets:
            self._tails[id] = handle._done
        self._active[handle.id] = handle
        task = asyncio.create_task(self._run(handle, dependencies, operation))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return handle

    def get(self, command_id: str) -> CommandRecord | None:
        handle = self._active.get(command_id)
        if handle is not None:
            return handle.snapshot()
        record = self._history.get(command_id)
        return record.model_copy(deep=True) if record is not None else None

    def records(self, limit: int = 100) -> list[CommandRecord]:
        """Bounded snapshots of recent history and every active command."""
        records = [*self._history.values(), *(h._record for h in self._active.values())]
        records.sort(key=lambda record: record.sequence)
        active = set(self._active)
        recent = {record.id for record in records[-limit:]} if limit > 0 else set()
        return [
            record.model_copy(deep=True)
            for record in records
            if record.id in active | recent
        ]

    def cancel(self, command_id: str) -> bool:
        handle = self._active.get(command_id)
        if handle is None or handle._cancel.is_set():
            return False
        handle._cancel.set()
        handle._record.cancellation_requested = True
        # A queued cancellation still waits out predecessors before releasing its
        # dependency. Otherwise a successor could overtake a running predecessor.
        return True

    @staticmethod
    def _unfinished(record: CommandRecord, status: Status, reason: str) -> None:
        for outcome in record.results:
            if outcome.status in {"queued", "running"}:
                outcome.status = status
                outcome.error = reason
                outcome.uncertain = outcome.attempted

    async def _run(
        self, handle: CommandHandle, dependencies: tuple, operation: Operation
    ) -> None:
        record = handle._record
        work = cancel_waiter = None
        try:
            await asyncio.gather(*(asyncio.shield(done) for done in dependencies))
            if record.superseded_by is not None:
                # Keep the dependency until predecessors drain; settling early
                # would let the replacement overtake an in-flight operation.
                record.status = "superseded"
                self._unfinished(record, "superseded", "superseded")
                return
            if handle._cancel.is_set():
                record.status, record.error = "cancelled", "cancelled"
                self._unfinished(record, "cancelled", "cancelled")
                return
            record.status = "running"
            record.started_at = monotonic()
            work = asyncio.create_task(operation(record))
            cancel_waiter = asyncio.create_task(handle._cancel.wait())
            done, _ = await asyncio.wait(
                (work, cancel_waiter),
                timeout=self.timeout,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if work in done:
                await work
                self._unfinished(record, "failed", "missing_outcome")
                record.status = (
                    "completed"
                    if all(r.status == "completed" for r in record.results)
                    else "failed"
                )
                if record.status == "failed":
                    record.error = "device_failure"
            else:
                cancelled = handle._cancel.is_set()
                terminal_status = "cancelled" if cancelled else "failed"
                record.error = "cancelled" if cancelled else "timeout"
                # Cancel exactly once. A synchronous socket worker cannot be
                # killed; adapter cleanup must finish before successors are released.
                work.cancel()
                await asyncio.gather(work, return_exceptions=True)
                record.status = terminal_status
                self._unfinished(record, record.status, record.error)
        except asyncio.CancelledError:
            record.status, record.error = "cancelled", "cancelled"
            self._unfinished(record, "cancelled", "cancelled")
        except Exception:
            record.status, record.error = "failed", "execution_error"
            self._unfinished(record, "failed", "execution_error")
        finally:
            if cancel_waiter is not None:
                cancel_waiter.cancel()
                await asyncio.gather(cancel_waiter, return_exceptions=True)
            record.finished_at = monotonic()
            self._active.pop(handle.id, None)
            for id in record.device_ids:
                if self._tails.get(id) is handle._done:
                    del self._tails[id]
            self._history[handle.id] = record.model_copy(deep=True)
            while len(self._history) > self.history_limit:
                self._history.popitem(last=False)
            handle._done.set_result(None)

    async def close(self) -> None:
        self._closed = True
        handles = list(self._active.values())
        for handle in handles:
            self.cancel(handle.id)
        await asyncio.gather(*(handle.wait() for handle in handles))
