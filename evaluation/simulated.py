"""Synthetic device adapter with seeded delays and an independent physical state."""

import asyncio
import random

from app.devices.base import SmartDevice
from app.schemas import DeviceState


class SimulatedDevice(SmartDevice):
    def __init__(
        self, id, room, initial=False, *, seed=0, write_delay=0.0, max_delay=0.0
    ):
        super().__init__(id, id, ["switch"], room)
        self.on = initial
        self.online = True
        self.writes: list[bool] = []
        self.random = random.Random(seed)
        self.write_delay = write_delay
        self.max_delay = max_delay

    async def _delay(self, fixed=0.0):
        delay = fixed + self.random.uniform(0, self.max_delay)
        if delay:
            await asyncio.sleep(delay)
        else:
            # Real suspension even at zero wall-clock delay; exercise interleavings.
            event = asyncio.Event()
            asyncio.get_running_loop().call_soon(event.set)
            await event.wait()

    def snapshot(self):
        return DeviceState(
            id=self.id,
            name=self.name,
            room=self.room,
            type="mock",
            capabilities=["switch"],
            online=self.online,
            on=self.on if self.online else None,
        )

    async def get_state(self):
        snapshot = self.snapshot()
        await self._delay()
        return snapshot

    async def _write(self, on):
        await self._delay(self.write_delay)
        if self.online:
            self.writes.append(on)
            self.on = on
        return self.snapshot()

    async def turn_on(self):
        return await self._write(True)

    async def turn_off(self):
        return await self._write(False)
