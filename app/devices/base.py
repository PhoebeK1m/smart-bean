from abc import ABC, abstractmethod

from app.schemas import DeviceState


class SmartDevice(ABC):
    def __init__(self, id: str, name: str, capabilities: list[str], room: str | None = None):
        self.id = id
        self.name = name
        self.capabilities = capabilities
        self.room = room

    @abstractmethod
    async def get_state(self) -> DeviceState: ...

    @abstractmethod
    async def turn_on(self) -> DeviceState: ...

    @abstractmethod
    async def turn_off(self) -> DeviceState: ...

    async def toggle(self) -> DeviceState:
        state = await self.get_state()
        if state.online and state.on:
            return await self.turn_off()
        return await self.turn_on()
