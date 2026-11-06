from app.devices.base import SmartDevice
from app.schemas import DeviceState


class MockDevice(SmartDevice):
    """In-memory device for development and demo use — no hardware required."""

    def __init__(
        self,
        id: str,
        name: str,
        capabilities: list[str],
        initial_on: bool = False,
        simulate_offline: bool = False,
        room: str | None = None,
    ):
        super().__init__(id, name, capabilities, room)
        self._on = initial_on
        self._offline = simulate_offline

    def _state(self) -> DeviceState:
        return DeviceState(
            id=self.id,
            name=self.name,
            type="mock",
            capabilities=self.capabilities,
            room=self.room,
            online=not self._offline,
            on=None if self._offline else self._on,
        )

    async def get_state(self) -> DeviceState:
        return self._state()

    async def turn_on(self) -> DeviceState:
        if not self._offline:
            self._on = True
        return self._state()

    async def turn_off(self) -> DeviceState:
        if not self._offline:
            self._on = False
        return self._state()
