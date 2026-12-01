"""Instrumented synthetic hardware. Controllers never inspect `physical` directly."""

import asyncio
from collections import deque
from contextvars import ContextVar
from time import monotonic

from app.devices.base import SmartDevice
from app.schemas import DeviceState

io_owner = ContextVar("experiment_io_owner", default=None)


class ExperimentDevice(SmartDevice):
    def __init__(
        self, id, room, initial=False, *, read_ms=50, write_ms=200, confirm_ms=50
    ):
        super().__init__(id, id.title(), ["switch"], room)
        self.physical = initial
        self.previous = initial
        self.online = True
        self.read_ms, self.write_ms, self.confirm_ms = read_ms, write_ms, confirm_ms
        self.fail_writes = 0
        self.fail_after_write = 0
        self.stale_reads = 0
        self.confirm_next = False
        self.on_read = self.on_write = None
        self.events = deque(maxlen=4096)
        self.reads = self.confirmations = self.write_attempts = self.applied_writes = 0
        self.read_entered, self.write_entered, self.confirm_entered = (
            asyncio.Event() for _ in range(3)
        )
        self.read_gate = self.write_gate = self.confirm_gate = None

    def state(self, value):
        return DeviceState(
            id=self.id,
            name=self.name,
            room=self.room,
            type="mock",
            capabilities=["switch"],
            online=self.online,
            on=value if self.online else None,
        )

    async def get_state(self):
        confirmation = self.confirm_next
        self.confirm_next = False
        self.reads += 1
        self.confirmations += int(confirmation)
        started = monotonic()
        value = self.physical
        if self.stale_reads:
            self.stale_reads -= 1
            value = self.previous
        # Capture at read start: changes during transport delay need another read.
        result = self.state(value)
        entered = self.confirm_entered if confirmation else self.read_entered
        gate = self.confirm_gate if confirmation else self.read_gate
        entered.set()
        if gate is not None:
            await gate.wait()
        await asyncio.sleep((self.confirm_ms if confirmation else self.read_ms) / 1000)
        self.events.append(
            {
                "kind": "confirmation" if confirmation else "read",
                "owner": io_owner.get(),
                "started_at": started,
                "finished_at": monotonic(),
                "on": result.on,
            }
        )
        if self.on_read:
            self.on_read(self.id, result, confirmation)
        return result

    async def _write(self, value):
        self.write_attempts += 1
        started = monotonic()
        if self.on_write:
            self.on_write(self.id, value)
        self.write_entered.set()
        if self.write_gate is not None:
            await self.write_gate.wait()
        await asyncio.sleep(self.write_ms / 1000)
        applied = False
        try:
            if self.fail_writes:
                self.fail_writes -= 1
                raise RuntimeError("Simulated write failure")
            if self.online:
                self.previous, self.physical = self.physical, value
                self.applied_writes += 1
                applied = True
            if self.fail_after_write:
                self.fail_after_write -= 1
                raise RuntimeError("Simulated lost acknowledgement after write")
            self.confirm_next = self.online
            return self.state(self.physical)
        finally:
            self.events.append(
                {
                    "kind": "write",
                    "owner": io_owner.get(),
                    "started_at": started,
                    "finished_at": monotonic(),
                    "target": value,
                    "applied": applied,
                }
            )

    async def turn_on(self):
        return await self._write(True)

    async def turn_off(self):
        return await self._write(False)

    def external_change(self, value):
        self.previous, self.physical = self.physical, value
        self.events.append(
            {"kind": "external", "finished_at": monotonic(), "on": value}
        )

    def clear_measurements(self):
        self.events.clear()
        self.reads = self.confirmations = self.write_attempts = self.applied_writes = 0
        self.read_entered.clear()
        self.write_entered.clear()
        self.confirm_entered.clear()

    def metrics(self):
        return {
            "reads": self.reads,
            "confirmation_reads": self.confirmations,
            "write_attempts": self.write_attempts,
            "applied_writes": self.applied_writes,
        }
