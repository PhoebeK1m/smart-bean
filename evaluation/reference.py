"""Sequential specification. Intentionally imports no production modules."""

from dataclasses import dataclass


@dataclass(frozen=True)
class PowerCommand:
    action: str
    device_ids: tuple[str, ...] = ()
    room: str | None = None


class Reference:
    def __init__(self, initial: dict[str, bool], rooms: dict[str, str]):
        self.states = dict(initial)
        self.rooms = dict(rooms)
        self.writes = {id: [] for id in initial}

    def apply(self, command: PowerCommand) -> dict[str, bool]:
        if command.action not in {"on", "off", "toggle"}:
            raise ValueError(command.action)
        targets = (
            sorted(id for id in self.states if self.rooms.get(id) == command.room)
            if command.room is not None
            else sorted(set(command.device_ids))
        )
        if not targets or any(id not in self.states for id in targets):
            raise KeyError("Unknown target")
        group_target = None
        if command.room is not None and command.action == "toggle":
            group_target = not all(self.states[id] for id in targets)
        result = {}
        for id in targets:
            if group_target is not None:
                target = group_target
            elif command.action == "toggle":
                target = not self.states[id]
            else:
                target = command.action == "on"
            self.states[id] = result[id] = target
            self.writes[id].append(target)
        return result
