"""Opt-in experiments; production DeviceManager and CommandScheduler stay unchanged."""

import asyncio
import copy
from collections import OrderedDict
from contextlib import AsyncExitStack
from time import monotonic
from uuid import uuid4

from app.devices.manager import DeviceManager
from app.devices.scheduler import DeviceOutcome, QueueFull
from evaluation.experiment_device import ExperimentDevice, io_owner

STRATEGIES = ("baseline", "fresh", "desired", "coalesce")
TERMINAL = {"completed", "coalesced", "failed"}


class TraceManager(DeviceManager):
    """Only observes the existing baseline's decisions; does not change them."""

    async def _apply(self, device, action, outcome):
        record = self.lab.records.get(io_owner.get())
        if record is not None and self.lab.strategy == "baseline":
            previous = self.get_state(device.id)
            record["logical_before"][device.id] = previous.on if previous else None
        await super()._apply(device, action, outcome)


class StrategyLab:
    def __init__(
        self, strategy="baseline", window_ms=0, *, initial=None, rooms=None, **delays
    ):
        if strategy not in STRATEGIES or window_ms not in {0, 25, 50, 100}:
            raise ValueError("Unknown strategy or batching window")
        self.strategy, self.window_ms = strategy, window_ms
        initial = initial or {"desk": False, "bedside": False, "porch": False}
        rooms = rooms or {
            id: "Outside" if id == "porch" else "Bedroom" for id in initial
        }
        self.manager = TraceManager(
            [
                {"id": id, "name": id.title(), "type": "mock", "room": rooms[id]}
                for id in initial
            ]
        )
        self.manager.lab = self
        self.devices = {
            id: ExperimentDevice(id, rooms[id], value, **delays)
            for id, value in initial.items()
        }
        self.manager._devices = self.devices
        for device in self.devices.values():
            device.on_read, device.on_write = self._trace_read, self._trace_write
        self.desired = {id: None for id in initial}
        self.needs_reconcile = set()
        self.records = OrderedDict()
        self.batches = OrderedDict()
        self._done = {}
        self._handles = {}
        self._active = set()
        self._observing = 0
        self._pending = []
        self._busy = set()
        self._tasks = set()
        self._pump_handle = None
        self._sequence = 0
        self.closed = False
        self.started_at = monotonic()
        self.first_accepted_at = self.converged_at = None

    async def initialize(self):
        await self.manager.refresh_all()
        self.desired = {state.id: state.on for state in self.manager.list_states()}
        for device in self.devices.values():
            device.clear_measurements()

    def _trace_read(self, id, state, confirmation):
        record = self.records.get(io_owner.get())
        if (
            record
            and self.strategy == "baseline"
            and record["action"] == "toggle"
            and not record["room_toggle"]
            and not confirmation
        ):
            record["logical_before"][id] = state.on

    def _trace_write(self, id, value):
        record = self.records.get(io_owner.get())
        if record and self.strategy == "baseline":
            record["logical_after"][id] = value
            self.desired[id] = value

    @staticmethod
    def transition(before, action, room_toggle):
        if action == "toggle":
            if any(value is None for value in before.values()):
                raise ValueError("Unknown state: toggle was not calculated")
            if room_toggle:
                return dict.fromkeys(before, not all(before.values()))
            return {id: not value for id, value in before.items()}
        return dict.fromkeys(before, action == "on")

    def submit(self, ids, action, *, room_toggle=False, source="API", received_at=None):
        began = received_at if received_at is not None else monotonic()
        ids = sorted(set(ids))
        if self.closed:
            raise RuntimeError("Experiment is closing")
        if (
            not ids
            or any(id not in self.devices for id in ids)
            or action not in {"on", "off", "toggle"}
        ):
            raise ValueError("Unknown target or action")
        if len(self._active) >= 256:
            raise QueueFull
        self._sequence += 1
        now = monotonic()
        record = {
            "id": uuid4().hex,
            "sequence": self._sequence,
            "action": action,
            "device_ids": ids,
            "room_toggle": room_toggle,
            "source": source,
            "strategy": self.strategy,
            "accepted_at": now,
            "started_at": None,
            "finished_at": None,
            "status": "queued",
            "logical_before": {},
            "logical_after": {},
            "results": [],
            "batch_id": None,
            "physical_execution": "individual",
            "acceptance_ms": 0.0,
            "error": None,
        }
        self.records[record["id"]] = record
        self._done[record["id"]] = asyncio.get_running_loop().create_future()
        self._active.add(record["id"])
        self.first_accepted_at = self.first_accepted_at or now
        self.converged_at = None
        if self.strategy == "desired":
            record["logical_before"] = {id: self.desired[id] for id in ids}
            try:
                record["logical_after"] = self.transition(
                    record["logical_before"], action, room_toggle
                )
                self.desired.update(record["logical_after"])
            except ValueError as error:
                record["status"], record["error"] = "failed", str(error)
                self._finish(record)
        if record["status"] != "failed":
            if self.strategy == "coalesce":
                self._pending.append(record)
                self._schedule_pump()
            else:
                token = io_owner.set(record["id"])
                try:
                    handle = (
                        self.manager.submit_command(
                            ids, action, room_toggle=room_toggle
                        )
                        if self.strategy == "baseline"
                        else self.manager.scheduler.submit(
                            ids,
                            action,
                            lambda internal: self._execute(record, internal),
                        )
                    )
                    self._handles[record["id"]] = handle
                    self._spawn(self._follow(record, handle))
                finally:
                    io_owner.reset(token)
        record["acceptance_ms"] = (monotonic() - began) * 1000
        self._trim()
        return copy.deepcopy(record)

    def _spawn(self, coroutine):
        task = asyncio.create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _trim(self):
        for key in list(self.records):
            if len(self.records) <= 1024:
                break
            if key not in self._active:
                del self.records[key], self._done[key]
                self._handles.pop(key, None)
        while len(self.batches) > 1024:
            self.batches.popitem(last=False)

    async def _execute(self, record, internal):
        record["started_at"], record["status"] = monotonic(), "running"
        ids = record["device_ids"]
        async with AsyncExitStack() as stack:
            for id in ids:
                await stack.enter_async_context(self.manager._locks[id])
            if self.strategy == "fresh":
                if record["action"] == "toggle":
                    observations = await asyncio.gather(*(self._read(id) for id in ids))
                    before = {
                        id: state.on if state.online else None
                        for id, state in zip(ids, observations)
                    }
                else:
                    before = {id: self.manager.get_state(id).on for id in ids}
                record["logical_before"] = before
                try:
                    record["logical_after"] = self.transition(
                        before, record["action"], record["room_toggle"]
                    )
                except ValueError:
                    for outcome in internal.results:
                        outcome.status, outcome.error = "failed", "unknown_toggle_state"
                    return
                self.desired.update(record["logical_after"])
            await asyncio.gather(
                *(
                    self.manager._apply(
                        self.devices[outcome.device_id],
                        "on" if record["logical_after"][outcome.device_id] else "off",
                        outcome,
                    )
                    for outcome in internal.results
                )
            )

    async def _follow(self, record, handle):
        result = await handle.wait()
        record.update(
            status="completed" if result.status == "completed" else "failed",
            started_at=result.started_at,
            error=result.error,
            results=[outcome.model_dump(mode="json") for outcome in result.results],
        )
        for outcome in result.results:
            if outcome.status != "completed":
                self.needs_reconcile.add(outcome.device_id)
            elif outcome.state and outcome.state.on == self.desired[outcome.device_id]:
                self.needs_reconcile.discard(outcome.device_id)
        self._finish(record)

    async def _read(self, id):
        state = await self.devices[id].get_state()
        return self.manager._publish(self.devices[id], state)

    def _finish(self, record):
        record["finished_at"] = monotonic()
        record["completion_ms"] = (record["finished_at"] - record["accepted_at"]) * 1000
        self._active.discard(record["id"])
        self._done[record["id"]].set_result(copy.deepcopy(record))
        if (
            not self._active
            and not self.needs_reconcile
            and all(
                self.manager.get_state(id).on == self.desired[id]
                and self.desired[id] is not None
                for id in self.devices
            )
        ):
            self.converged_at = monotonic()

    async def wait(self, id):
        return await asyncio.shield(self._done[id])

    def _schedule_pump(self, delay=0):
        if self._pump_handle is not None:
            self._pump_handle.cancel()
        self._pump_handle = asyncio.get_running_loop().call_later(delay, self._pump)

    def _pump(self):
        self._pump_handle = None
        # Connected target sets form batches; whole groups are never split around
        # conflicting individual requests. Disjoint components run independently.
        components = []
        for record in self._pending:
            targets, members = set(record["device_ids"]), [record]
            remaining = []
            for old_targets, old_members in components:
                if targets & old_targets:
                    targets |= old_targets
                    members += old_members
                else:
                    remaining.append((old_targets, old_members))
            components = [*remaining, (targets, members)]
        next_delay = None
        for targets, members in components:
            if targets & self._busy:
                continue
            members.sort(key=lambda record: record["sequence"])
            delay = members[0]["accepted_at"] + self.window_ms / 1000 - monotonic()
            if delay > 0:
                next_delay = delay if next_delay is None else min(next_delay, delay)
                continue
            member_ids = {record["id"] for record in members}
            self._pending = [
                record for record in self._pending if record["id"] not in member_ids
            ]
            self._busy |= targets
            self._spawn(self._batch(sorted(targets), members))
        if next_delay is not None:
            self._schedule_pump(next_delay)

    async def _batch(self, ids, members):
        batch = {
            "id": uuid4().hex,
            "commands": [r["sequence"] for r in members],
            "device_ids": ids,
            "started_at": monotonic(),
            "finished_at": None,
            "status": "running",
            "initial": {},
            "final": {},
            "results": [],
            "writes": 0,
        }
        self.batches[batch["id"]] = batch
        for record in members:
            record.update(
                status="running",
                started_at=batch["started_at"],
                batch_id=batch["id"],
                physical_execution="shared batch" if len(members) > 1 else "batch",
            )
        token = io_owner.set(batch["id"])
        try:
            async with AsyncExitStack() as stack:
                for id in ids:
                    await stack.enter_async_context(self.manager._locks[id])
                observations = await asyncio.gather(*(self._read(id) for id in ids))
                current = {
                    id: state.on if state.online else None
                    for id, state in zip(ids, observations)
                }
                if any(value is None for value in current.values()):
                    raise ValueError(
                        "Batch initial state unavailable; no writes dispatched"
                    )
                batch["initial"] = dict(current)
                for record in members:
                    before = {id: current[id] for id in record["device_ids"]}
                    record["logical_before"] = before
                    record["logical_after"] = self.transition(
                        before, record["action"], record["room_toggle"]
                    )
                    current.update(record["logical_after"])
                batch["final"] = dict(current)
                self.desired.update(current)

                async def apply_final(id):
                    outcome = DeviceOutcome(device_id=id)
                    if current[id] != batch["initial"][id]:
                        batch["writes"] += 1
                        await self.manager._apply(
                            self.devices[id], "on" if current[id] else "off", outcome
                        )
                    else:
                        # A no-op still needs a fresh final observation.
                        self.devices[id].confirm_next = True
                        state = await self._read(id)
                        outcome.state = state
                        outcome.status = (
                            "completed"
                            if state.online and state.on == current[id]
                            else "failed"
                        )
                        if outcome.status == "failed":
                            outcome.error = "verification_mismatch"
                    return outcome

                outcomes = await asyncio.gather(*(apply_final(id) for id in ids))
                batch["results"] = [
                    outcome.model_dump(mode="json") for outcome in outcomes
                ]
                batch["status"] = (
                    "converged"
                    if all(outcome.status == "completed" for outcome in outcomes)
                    else "failed"
                )
                for outcome in outcomes:
                    if outcome.status == "completed":
                        self.needs_reconcile.discard(outcome.device_id)
                    else:
                        self.needs_reconcile.add(outcome.device_id)
                for record in members:
                    record["status"] = (
                        ("coalesced" if len(members) > 1 else "completed")
                        if batch["status"] == "converged"
                        else "failed"
                    )
                    record["results"] = [
                        {
                            **result,
                            "scope": "batch final state; intermediate command not individually executed",
                        }
                        for result in batch["results"]
                        if result["device_id"] in record["device_ids"]
                    ]
        except Exception as error:  # noqa: BLE001 -- settle every receipt at the batch failure boundary
            batch["status"], batch["error"] = "failed", str(error)
            self.needs_reconcile.update(ids)
            for record in members:
                record["status"], record["error"] = "failed", str(error)
        finally:
            io_owner.reset(token)
            batch["finished_at"] = monotonic()
            for record in members:
                self._finish(record)
            self._busy.difference_update(ids)
            self._schedule_pump()

    async def observe(self):
        # Observations publish under the same locks as writes and confirmation.
        async def one(id):
            async with self.manager._locks[id]:
                state = await self._read(id)
                busy = any(
                    id in self.records[key]["device_ids"] for key in self._active
                )
                if state.online and not busy and id not in self.needs_reconcile:
                    self.desired[id] = state.on

        self._observing += 1
        try:
            await asyncio.gather(*(one(id) for id in self.devices))
        finally:
            self._observing -= 1

    def reconcile(self, source="reconcile"):
        if self.strategy != "desired":
            raise ValueError(
                "Explicit desired-state reconciliation is only for desired mode"
            )
        # ON/OFF receipts preserve current intent; a logical TOGGLE is never retried.
        targets = [
            (id, value)
            for id, value in self.desired.items()
            if value is not None
            and (self.manager.get_state(id).on != value or id in self.needs_reconcile)
        ]
        if len(self._active) + len(targets) > 256:
            raise QueueFull
        return [
            self.submit([id], "on" if value else "off", source=source)
            for id, value in targets
        ]

    def snapshot(self):
        records = []
        for record in self.records.values():
            item = copy.deepcopy(record)
            if self.strategy != "coalesce" and record["id"] in self._active:
                # Baseline execution is owned by the unchanged scheduler.
                internal = self._handles[record["id"]].snapshot()
                item["started_at"], item["status"] = (
                    internal.started_at,
                    internal.status,
                )
            records.append(item)
        totals = {
            key: sum(device.metrics()[key] for device in self.devices.values())
            for key in (
                "reads",
                "confirmation_reads",
                "write_attempts",
                "applied_writes",
            )
        }
        return {
            "strategy": self.strategy,
            "window_ms": self.window_ms,
            "started_at": self.started_at,
            "now": monotonic(),
            "active": len(self._active),
            "observing": self._observing,
            "commands": records,
            "batches": copy.deepcopy(list(self.batches.values())),
            "devices": [
                {
                    "id": id,
                    "room": device.room,
                    "physical": device.physical,
                    "reported": self.manager.get_state(id).on,
                    "reported_online": self.manager.get_state(id).online,
                    "desired": self.desired[id],
                    "needs_reconcile": id in self.needs_reconcile,
                    "online": device.online,
                    "read_ms": device.read_ms,
                    "write_ms": device.write_ms,
                    "confirm_ms": device.confirm_ms,
                    **device.metrics(),
                }
                for id, device in self.devices.items()
            ],
            "metrics": {
                **totals,
                "confirmed_convergence_ms": (self.converged_at - self.first_accepted_at)
                * 1000
                if self.converged_at and self.first_accepted_at
                else None,
            },
            "simulation": True,
        }

    async def close(self):
        self.closed = True
        # Dispatched work is drained, never canceled to improve a benchmark.
        if self._active:
            await asyncio.gather(*(self.wait(id) for id in list(self._active)))
        if self._pump_handle:
            self._pump_handle.cancel()
        await self.manager.stop_polling()
