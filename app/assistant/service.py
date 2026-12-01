"""Allowlisted adapters over Bean services. No prompts, histories, or raw keys."""

import asyncio
import datetime as dt
from zoneinfo import ZoneInfo

from app.assistant.commands import normalize, parse_message
from app.assistant.models import AssistantResponse, Choice, Command
from app.assistant.schedule import free_intervals
from app.devices.scheduler import QueueFull, SchedulerClosed

HELP = "Try time, weather, schedule, free time, or device control."


class AssistantService:
    def __init__(self, devices, weather, calendar, settings):
        self.devices = devices
        self.weather = weather
        self.calendar = calendar
        self.settings = settings
        self.timezone = ZoneInfo(settings.bean_timezone)
        self._lock = asyncio.Lock()

    def now(self) -> dt.datetime:
        return dt.datetime.now(self.timezone)

    def clock(self, instant: dt.datetime) -> str:
        return instant.astimezone(self.timezone).strftime("%I:%M %p").lstrip("0")

    async def respond(self, message: str) -> AssistantResponse:
        command = parse_message(message)
        if command is not None and command.tool in {
            "set_device",
            "set_room",
            "toggle_room",
            "set_all",
        }:
            # The command scheduler owns accepted work; other assistant requests
            # must not reject independent device submissions as globally busy.
            return await self._respond_command(command)
        if self._lock.locked():
            return AssistantResponse(status="busy", text="Still working. Please wait.")
        async with self._lock:
            try:
                command = parse_message(message)
                if command is None:
                    return AssistantResponse(status="unsupported", text=HELP)
                return await asyncio.wait_for(
                    self.execute(command), self.settings.bean_assistant_timeout
                )
            except TimeoutError:
                return AssistantResponse(
                    status="error",
                    text="Request timed out. Device changes are uncertain; check before retrying.",
                )
            except Exception:
                return AssistantResponse(
                    status="error",
                    text="Request failed. Check any device changes before retrying.",
                )

    async def _respond_command(self, command):
        try:
            return await asyncio.wait_for(
                self.execute(command), self.settings.bean_assistant_timeout
            )
        except QueueFull:
            return AssistantResponse(
                status="busy",
                text="Command queue is full. This request was not accepted.",
            )
        except SchedulerClosed:
            return AssistantResponse(
                status="error", text="Bean is stopping. This request was not accepted."
            )
        except TimeoutError:
            return AssistantResponse(
                status="error",
                text="Still executing. Check command status before retrying.",
            )
        except Exception:
            return AssistantResponse(
                status="error",
                text="Request failed. Check any device changes before retrying.",
            )

    async def execute(self, command: Command) -> AssistantResponse:
        # Revalidate even internal calls; tools are a fixed allowlist, never getattr.
        command = Command.model_validate(command.model_dump(exclude_unset=True))
        tools = {
            "time": self.get_time,
            "location": self.get_location,
            "weather": self.get_weather,
            "next_event": self.get_next_event,
            "schedule": self.get_schedule,
            "free_time": self.find_free_time,
            "devices": self.get_devices,
            "offline_devices": self.get_offline_devices,
            "device_state": self.device_action,
            "set_device": self.device_action,
            "set_room": self.room_action,
            "toggle_room": self.room_action,
            "set_all": self.all_devices_action,
        }
        response = await tools[command.tool](command)
        response.tool = command.tool
        return response

    async def get_time(self, command):
        now = self.now()
        return AssistantResponse(
            status="ok",
            text=f"It's {self.clock(now)}.",
            data={"now": now.isoformat(), "timezone": self.settings.bean_timezone},
        )

    async def get_location(self, command):
        return AssistantResponse(
            status="ok",
            text=f"Configured location: {self.settings.bean_location}.",
            data={"location": self.settings.bean_location},
        )

    async def get_weather(self, command):
        if command.period in {"tomorrow", "week"}:
            forecast = await self.weather.get_forecast()
            today = self.now().date()
            dates = [
                today + dt.timedelta(days=i)
                for i in (range(7) if command.period == "week" else [1])
            ]
            by_date = {day.date: day for day in forecast.days}
            if not forecast.available or any(
                date.isoformat() not in by_date for date in dates
            ):
                return AssistantResponse(
                    status="error",
                    text="Forecast unavailable. Try again later.",
                )
            days = [by_date[date.isoformat()] for date in dates]
            lines = [
                f"{date.strftime('%a')}: {day.condition}, high {day.high:g}°, low {day.low:g}°, precipitation {day.rain_chance:g}%."
                for date, day in zip(dates, days)
            ]
            return AssistantResponse(
                status="ok",
                text=(
                    f"Tomorrow: {days[0].condition}, high {days[0].high:g}°{forecast.unit}, "
                    f"low {days[0].low:g}°{forecast.unit}, precipitation {days[0].rain_chance:g}%."
                    if command.period == "tomorrow"
                    else f"7 days starting today ({forecast.unit}):\n"
                    + "\n".join(lines)
                ),
                data={
                    "unit": forecast.unit,
                    "days": [day.model_dump() for day in days],
                },
            )
        weather = await self.weather.get()
        if not weather.available:
            return AssistantResponse(
                status="error", text="Current weather is unavailable."
            )
        return AssistantResponse(
            status="ok",
            text=f"{weather.condition}, {weather.temperature}°{weather.unit}. High {weather.high}°, low {weather.low}°.",
            data=weather.model_dump(),
        )

    async def get_next_event(self, command):
        if command.target:
            now = self.now()
            schedule = await self.calendar.get_events_between(
                now, now + dt.timedelta(days=7)
            )
            if not schedule.configured or not schedule.available:
                return self.calendar_unavailable(schedule.configured)
            matches = [
                e
                for e in schedule.events
                if command.target in normalize(e.summary).split()
            ]
            if not matches:
                return AssistantResponse(
                    status="ok",
                    text=f"No '{command.target}' events in the next 7 days.",
                )
            event = matches[0]
            start, summary, all_day = event.start, event.summary, event.all_day
        else:
            result = await self.calendar.get_next_event()
            if not result.configured or not result.available:
                return self.calendar_unavailable(result.configured)
            if result.event is None:
                return AssistantResponse(
                    status="ok",
                    text="No upcoming events.",
                )
            start, summary, all_day = (
                result.event.start_iso,
                result.event.summary,
                result.event.all_day,
            )
        instant = dt.datetime.fromisoformat(start)
        if instant.tzinfo is None:
            instant = instant.replace(tzinfo=self.timezone)
        when = instant.astimezone(self.timezone).strftime("%a, %b %d")
        timing = "all day" if all_day else self.clock(instant)
        minutes = int(
            (
                instant.astimezone(dt.timezone.utc)
                - self.now().astimezone(dt.timezone.utc)
            ).total_seconds()
            // 60
        )
        countdown = "Already started." if minutes < 0 else f"In {minutes} minutes."
        return AssistantResponse(
            status="ok",
            text=f"{summary} — {when}, {timing}. {countdown}",
            data={"summary": summary, "start": start, "all_day": all_day},
        )

    @staticmethod
    def calendar_unavailable(configured):
        return AssistantResponse(
            status="error",
            text="Calendar unavailable; schedule unconfirmed."
            if configured
            else "Connect Google Calendar and select Events calendars in Settings.",
        )

    def window(self, period: str, *, free=False):
        now = self.now()
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        if period == "tomorrow":
            start += dt.timedelta(days=1)
        elif period == "day after tomorrow":
            start += dt.timedelta(days=2)
        elif period in {
            "monday",
            "tuesday",
            "wednesday",
            "thursday",
            "friday",
            "saturday",
            "sunday",
        }:
            weekday = [
                "monday",
                "tuesday",
                "wednesday",
                "thursday",
                "friday",
                "saturday",
                "sunday",
            ].index(period)
            start += dt.timedelta(days=(weekday - start.weekday()) % 7)
        elif period in {"this week", "next week", "this weekend"}:
            start -= dt.timedelta(days=start.weekday())
            if period == "next week":
                start += dt.timedelta(days=7)
            if period == "this weekend":
                start += dt.timedelta(days=5)
            return start, start + dt.timedelta(
                days=2 if period == "this weekend" else 7
            )
        end = start + dt.timedelta(days=1)
        if period == "this afternoon":
            start, end = start.replace(hour=12), start.replace(hour=18)
        elif period == "tonight":
            start = start.replace(hour=18)
        elif free:
            start, end = start.replace(hour=9), start.replace(hour=17)
        if free:
            start = max(start, now)
        return start, end

    async def get_schedule(self, command):
        start, end = self.window(command.period)
        result = await self.calendar.get_events_between(start, end)
        if not result.configured or not result.available:
            return self.calendar_unavailable(result.configured)
        lines = [f"{command.period.capitalize()}:"]
        for event in result.events[:20]:
            when = (
                "All day"
                if event.all_day
                else self.clock(dt.datetime.fromisoformat(event.start))
            )
            if command.period in {"this week", "next week", "this weekend"}:
                instant = dt.datetime.fromisoformat(event.start)
                if instant.tzinfo is None:
                    instant = instant.replace(tzinfo=self.timezone)
                date = instant.astimezone(self.timezone).strftime("%a %b %d")
                when = f"{date}, {when}"
            lines.append(f"{when} — {event.summary}")
        if not result.events:
            lines = [f"No events {command.period}."]
        if len(result.events) > 20:
            lines.append(f"Plus {len(result.events) - 20} more events.")
        return AssistantResponse(
            status="ok",
            text="\n".join(lines),
            data={
                "events": [e.model_dump() for e in result.events[:20]],
                "total": len(result.events),
            },
        )

    async def find_free_time(self, command):
        start, end = self.window(command.period, free=True)
        scope = {"this afternoon": "noon–6 PM", "tonight": "6 PM–midnight"}.get(
            command.period, "9 AM–5 PM"
        )
        if start >= end:
            return AssistantResponse(
                status="ok",
                text=f"The {scope} window has ended. Try tomorrow.",
            )
        result = await self.calendar.get_events_between(start, end)
        if not result.configured or not result.available:
            return self.calendar_unavailable(result.configured)
        windows = free_intervals(start, end, result.events, command.minutes)
        intro = (
            f"{command.minutes}+ minutes {command.period} ({scope}, Events calendars):"
        )
        if windows:
            text = (
                intro
                + "\n"
                + "; ".join(
                    f"{self.clock(left)}–{self.clock(right)}"
                    for left, right in windows[:5]
                )
                + "."
            )
        else:
            text = intro + "\nNo free slots."
        return AssistantResponse(
            status="ok",
            text=text,
            data={
                "windows": [
                    {"start": left.isoformat(), "end": right.isoformat()}
                    for left, right in windows
                ],
                "minutes": command.minutes,
            },
        )

    @staticmethod
    def device_data(device):
        return {
            key: getattr(device, key) for key in ("id", "name", "room", "online", "on")
        }

    async def get_devices(self, command):
        devices = self.devices.list_states()
        text = "\n".join(
            f"{d.name} ({d.id}) — {'ON' if d.on else 'OFF' if d.online else 'offline'}"
            for d in devices
        )
        return AssistantResponse(
            status="ok",
            text="Last known device states:\n" + text
            if devices
            else "No devices are configured.",
            data={"devices": [self.device_data(d) for d in devices]},
        )

    async def get_offline_devices(self, command):
        devices = [device for device in self.devices.list_states() if not device.online]
        return AssistantResponse(
            status="ok",
            text=(
                "Last known offline devices:\n"
                + "\n".join(f"{d.name} ({d.id})" for d in devices)
            )
            if devices
            else "No devices are currently reported offline.",
            data={"devices": [self.device_data(d) for d in devices]},
        )

    def matching_devices(self, target):
        target = normalize(target)
        devices = self.devices.list_states()
        matches = [d for d in devices if normalize(d.id) == target]
        if not matches:
            matches = [
                d
                for d in devices
                if target in {normalize(d.name), normalize(f"{d.room or ''} {d.name}")}
            ]
        if not matches and target.startswith("the "):
            matches = [d for d in devices if normalize(d.name) == target[4:]]
        return matches

    async def room_action(self, command):
        target = normalize(command.target)
        devices = [
            device
            for device in self.devices.list_states()
            if device.room and normalize(device.room) == target
        ]
        if not devices:
            return AssistantResponse(
                status="clarification",
                text="Unknown room tag. Use the exact room name. No devices changed.",
            )
        return await self.group_action(
            command, devices, devices[0].room, room=devices[0].room
        )

    async def all_devices_action(self, command):
        devices = [
            device
            for device in self.devices.list_states()
            if "switch" in device.capabilities
        ]
        label = "All devices"
        if command.exclude is not None:
            matches = self.matching_devices(command.exclude)
            if len(matches) != 1:
                return AssistantResponse(
                    status="clarification",
                    text="Name exactly one device to leave unchanged. Nothing changed.",
                    choices=[
                        Choice(
                            label=f"{d.name} — {d.room or 'No room'} ({d.id})",
                            message=f"Turn off everything except {d.id}",
                        )
                        for d in matches
                    ],
                )
            excluded = matches[0]
            devices = [device for device in devices if device.id != excluded.id]
            label = f"All devices except {excluded.name}"
        if not devices:
            return AssistantResponse(
                status="clarification",
                text="No devices support on/off. Nothing changed.",
            )
        return await self.group_action(command, devices, label)

    async def group_action(self, command, devices, label, *, room=None):
        toggle = command.tool == "toggle_room"
        handle = self.devices.submit_command(
            [device.id for device in devices],
            "toggle" if toggle else "on" if command.on else "off",
            **({"room_toggle": True} if toggle else {}),
        )
        record = await handle.wait()
        names = {device.id: device.name for device in devices}
        results = [
            {
                "id": outcome.device_id,
                "name": names[outcome.device_id],
                "status": "ok" if outcome.status == "completed" else "error",
                "text": (
                    f"{names[outcome.device_id]} is {'ON' if outcome.state.on else 'OFF'}."
                    if outcome.status == "completed"
                    else f"Couldn't confirm {names[outcome.device_id]}'s state. Check it before retrying."
                ),
            }
            for outcome in record.results
        ]
        confirmed = sum(result["status"] == "ok" for result in results)
        state = "ON" if command.on else "OFF"
        text = f"{label}: {confirmed} of {len(devices)} devices confirmed" + (
            " after toggle." if toggle else f" {state}."
        )
        if toggle:
            text += "\n" + "\n".join(
                result["text"] for result in results if result["status"] == "ok"
            )
        failures = [result["text"] for result in results if result["status"] != "ok"]
        if failures:
            text += "\n" + "\n".join(failures)
        return AssistantResponse(
            status="ok" if not failures else "error",
            text=text,
            data={
                "command_id": handle.id,
                **({"room": room} if room is not None else {}),
                **({"action": "toggle"} if toggle else {"on": command.on}),
                "confirmed": confirmed,
                "devices": results,
            },
        )

    async def device_action(self, command):
        matches = self.matching_devices(command.target)
        if not matches:
            return AssistantResponse(
                status="clarification",
                text="Unknown device. Try 'List devices', then use its name or ID.",
            )
        if len(matches) > 1:
            prefix = (
                f"turn {'on' if command.on else 'off'} "
                if command.tool == "set_device"
                else "check "
            )
            return AssistantResponse(
                status="clarification",
                text="Which device? Nothing changed.",
                choices=[
                    Choice(
                        label=f"{d.name} — {d.room or 'No room'} ({d.id})",
                        message=prefix + d.id,
                    )
                    for d in matches
                ],
            )
        device = matches[0]
        if "switch" not in device.capabilities:
            return AssistantResponse(
                status="error", text="This device doesn't support power control."
            )
        if command.tool == "set_device":
            handle = self.devices.submit_command(
                [device.id], "on" if command.on else "off"
            )
            record = await handle.wait()
            current = record.results[0].state
            if record.status != "completed" or current is None:
                return AssistantResponse(
                    status="error",
                    text=f"I couldn't confirm {device.name}'s state. Check it before retrying.",
                    data={"command_id": handle.id},
                )
        else:
            current = await self.devices.refresh_device(device.id)
        if not current.online:
            return AssistantResponse(
                status="error",
                text=f"I couldn't confirm {device.name}'s state. Check it before retrying.",
            )
        if command.tool == "set_device" and current.on is not command.on:
            return AssistantResponse(
                status="error",
                text=f"{device.name}: requested state unconfirmed. Check before retrying.",
            )
        return AssistantResponse(
            status="ok",
            text=f"{current.name} is {'ON' if current.on else 'OFF'}.",
            data={
                **self.device_data(current),
                **({"command_id": handle.id} if command.tool == "set_device" else {}),
            },
        )
