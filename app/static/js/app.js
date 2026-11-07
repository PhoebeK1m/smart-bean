(() => {
  "use strict";

  const WEATHER_POLL_MS = 5 * 60 * 1000;
  const CALENDAR_POLL_MS = 5 * 60 * 1000;
  const REMINDERS_POLL_MS = 5 * 60 * 1000;
  const COUNTDOWN_TICK_MS = 30 * 1000;
  const DEVICE_POLL_MS = 5 * 1000;
  const META_RESYNC_MS = 15 * 60 * 1000;
  const REMOVE_CONFIRM_MS = 3 * 1000;

  const DARK_START_HOUR = 21; // 9pm
  const DARK_END_HOUR = 9; // 9am

  const state = {
    timezone: "UTC",
    units: "fahrenheit",
    serverOffsetMs: 0,
    weather: null,
    calendar: null,
    devices: new Map(),
    pending: new Set(),
    reminders: null, // null = not yet loaded; {configured, items}
  };

  let currentRoomDetail = null;

  // ---------- swipeable pages: Calendar Events | Home | Lights ----------

  const PAGE_CALENDAR = 0;
  const PAGE_HOME = 1;
  const PAGE_LIGHTS = 2;
  const SWIPE_THRESHOLD_PX = 40;

  let currentPage = PAGE_HOME;
  let dragStartX = null;
  let dragStartY = null;
  let dragged = false;

  function goToPage(index) {
    currentPage = Math.max(PAGE_CALENDAR, Math.min(PAGE_LIGHTS, index));
    document.getElementById("pages-track").style.transform = `translateX(-${currentPage * (100 / 3)}%)`;
  }

  function initPageSwipe() {
    const viewport = document.getElementById("pages-viewport");

    viewport.addEventListener("pointerdown", (e) => {
      dragStartX = e.clientX;
      dragStartY = e.clientY;
      dragged = false;
    });

    viewport.addEventListener("pointermove", (e) => {
      if (dragStartX === null) return;
      const dx = e.clientX - dragStartX;
      const dy = e.clientY - dragStartY;
      if (!dragged && Math.abs(dx) > 10 && Math.abs(dx) > Math.abs(dy)) {
        dragged = true;
      }
    });

    viewport.addEventListener("pointerup", (e) => {
      if (dragStartX === null) return;
      const dx = e.clientX - dragStartX;
      const dy = e.clientY - dragStartY;
      if (dragged && Math.abs(dx) > SWIPE_THRESHOLD_PX && Math.abs(dx) > Math.abs(dy)) {
        goToPage(currentPage + (dx < 0 ? 1 : -1));
      }
      dragStartX = null;
      dragStartY = null;
    });
  }

  function getSyncedNow() {
    return new Date(Date.now() + state.serverOffsetMs);
  }

  function partsToMap(parts) {
    const map = {};
    for (const part of parts) {
      map[part.type] = part.value;
    }
    return map;
  }

  function formatClockTime(date, tz) {
    const parts = partsToMap(
      new Intl.DateTimeFormat("en-US", {
        timeZone: tz,
        hour: "2-digit",
        minute: "2-digit",
        hour12: true,
      }).formatToParts(date)
    );
    const period = (parts.dayPeriod || "").toUpperCase();
    return `${parts.hour}:${parts.minute} ${period}`;
  }

  function formatClockDate(date, tz) {
    const parts = partsToMap(
      new Intl.DateTimeFormat("en-US", {
        timeZone: tz,
        weekday: "short",
        month: "short",
        day: "2-digit",
      }).formatToParts(date)
    );
    return `${parts.weekday.toUpperCase()}  ${parts.month.toUpperCase()} ${parts.day}`;
  }

  function formatCountdown(start, now) {
    const diffMin = Math.round((start - now) / 60000);
    if (diffMin <= 0) return "NOW";
    const h = Math.floor(diffMin / 60);
    const m = diffMin % 60;
    return h > 0 ? `IN ${h}H ${m}M` : `IN ${m}M`;
  }

  // ---------- theme ----------

  function isDarkHours(date, tz) {
    const hour = parseInt(
      new Intl.DateTimeFormat("en-US", { timeZone: tz, hour: "2-digit", hourCycle: "h23" }).format(date),
      10
    );
    return hour >= DARK_START_HOUR || hour < DARK_END_HOUR;
  }

  function applyTheme(now) {
    const theme = isDarkHours(now, state.timezone) ? "dark" : "light";
    if (document.documentElement.dataset.theme !== theme) {
      document.documentElement.dataset.theme = theme;
    }
  }

  // ---------- clock ----------

  function renderClock() {
    const now = getSyncedNow();
    document.getElementById("clock").textContent = formatClockTime(now, state.timezone);
    document.getElementById("date").textContent = formatClockDate(now, state.timezone);
    applyTheme(now);
  }

  async function refreshMeta() {
    try {
      const res = await fetch("/api/meta");
      const meta = await res.json();
      state.timezone = meta.timezone;
      state.units = meta.units;
      state.serverOffsetMs = Date.parse(meta.now_iso) - Date.now();
    } catch (e) {
      // keep previous sync; the clock just drifts slightly until the next try
    }
    renderClock();
  }

  // ---------- weather ----------

  function weatherSymbol(condition, isDay) {
    const normalized = condition.toLowerCase();
    const svg = (content) => `<svg viewBox="0 0 40 40" width="40" height="40" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${content}</svg>`;
    const cloud = '<path d="M9 25h21a6 6 0 0 0 0-12 9 9 0 0 0-17-1A7 7 0 0 0 9 25Z"/>';

    if (normalized.includes("thunder")) {
      return svg(`${cloud}<path d="m22 27-4 6h4l-3 5"/>`);
    }
    if (normalized.includes("snow")) {
      return svg(`${cloud}<path d="M14 30v5m-2.2-3.8 4.4 2.6m0-2.6-4.4 2.6M27 30v5m-2.2-3.8 4.4 2.6m0-2.6-4.4 2.6"/>`);
    }
    if (normalized.includes("rain") || normalized.includes("shower") || normalized.includes("drizzle")) {
      return svg(`${cloud}<path d="m14 29-2 5m9-5-2 5m9-5-2 5"/>`);
    }
    if (normalized.includes("fog")) {
      return svg('<path d="M7 14h26M4 20h25M10 26h26M6 32h23"/>');
    }
    if (normalized.includes("cloud") || normalized.includes("partly")) {
      return svg(cloud);
    }
    if (normalized.includes("clear")) {
      if (!isDay) {
        return svg('<path d="M26 5a15 15 0 1 0 9 23A15 15 0 0 1 26 5Z"/>');
      }
      return svg('<circle cx="20" cy="20" r="7"/><path d="M20 4v5m0 22v5M4 20h5m22 0h5M8.7 8.7l3.5 3.5m15.6 15.6 3.5 3.5m0-22.6-3.5 3.5M12.2 27.8l-3.5 3.5"/>');
    }
    return svg('<circle cx="20" cy="20" r="9"/>');
  }

  function renderWeather() {
    const tempEl = document.getElementById("weather-temp");
    const symbolEl = document.getElementById("weather-symbol");
    const condEl = document.getElementById("weather-condition");
    const hiloEl = document.getElementById("weather-hilo");
    const w = state.weather;
    if (!w || !w.available) {
      tempEl.textContent = "--°";
      symbolEl.innerHTML = "";
      condEl.textContent = "WEATHER UNAVAILABLE";
      hiloEl.textContent = "";
      return;
    }
    tempEl.textContent = `${Math.round(w.temperature)}°`;
    // Older servers may omit is_day; approximate daylight in the configured
    // timezone until the backend is restarted with the new weather field.
    const hour = Number(new Intl.DateTimeFormat("en-US", {
      timeZone: state.timezone, hour: "2-digit", hourCycle: "h23",
    }).format(getSyncedNow()));
    const isDay = w.is_day ?? (hour >= 6 && hour < 18);
    symbolEl.innerHTML = weatherSymbol(w.condition, isDay);
    condEl.textContent = w.condition.toUpperCase();
    hiloEl.textContent = `H ${Math.round(w.high)}°  L ${Math.round(w.low)}°`;
  }

  async function refreshWeather() {
    try {
      const res = await fetch("/api/weather");
      state.weather = await res.json();
    } catch (e) {
      state.weather = { available: false };
    }
    renderWeather();
  }

  // ---------- calendar: next event ----------

  function renderNext() {
    const el = document.getElementById("next-content");
    const cal = state.calendar;

    if (!cal || !cal.configured) {
      el.className = "next-content placeholder";
      el.textContent = "CALENDAR NOT CONNECTED";
      return;
    }

    if (!cal.event) {
      el.className = "next-content placeholder";
      el.textContent = cal.available ? "NO MORE EVENTS TODAY" : "CALENDAR UNAVAILABLE";
      return;
    }

    const ev = cal.event;
    const start = new Date(ev.start_iso);
    const now = getSyncedNow();

    el.className = "next-content";
    el.innerHTML = "";

    const nameEl = document.createElement("div");
    nameEl.className = "next-event-name";
    nameEl.textContent = ev.summary;

    const metaEl = document.createElement("div");
    metaEl.className = "next-event-meta";

    const timeEl = document.createElement("div");
    timeEl.className = "next-event-time";

    const countEl = document.createElement("div");
    countEl.className = "next-event-countdown";

    if (ev.all_day) {
      timeEl.textContent = "ALL DAY";
    } else {
      timeEl.textContent = formatClockTime(start, state.timezone);
      countEl.textContent = formatCountdown(start, now);
    }

    metaEl.appendChild(timeEl);
    metaEl.appendChild(countEl);
    el.appendChild(nameEl);
    el.appendChild(metaEl);
  }

  async function refreshCalendar() {
    try {
      const res = await fetch("/api/calendar/next");
      state.calendar = await res.json();
    } catch (e) {
      state.calendar = state.calendar
        ? { ...state.calendar, available: false }
        : { configured: true, available: false, event: null };
    }
    renderNext();
  }

  // ---------- reminders ----------

  function renderReminders() {
    const container = document.getElementById("reminders-container");
    const r = state.reminders;

    if (!r) {
      container.className = "reminders-list placeholder";
      container.textContent = "LOADING…";
      return;
    }
    if (!r.configured) {
      container.className = "reminders-list placeholder";
      container.textContent = "REMINDERS NOT CONFIGURED";
      return;
    }
    if (r.items.length === 0) {
      container.className = "reminders-list";
      container.textContent = "";
      return;
    }

    container.className = "reminders-list";
    container.innerHTML = "";
    for (const item of r.items) {
      const row = document.createElement("button");
      row.type = "button";
      row.className = "reminder-row";
      if (item.checked) row.classList.add("checked");

      const box = document.createElement("span");
      box.className = "reminder-checkbox";
      box.textContent = item.checked ? "[x]" : "[ ]";

      const summary = document.createElement("span");
      summary.className = "reminder-summary";
      summary.textContent = item.summary;

      row.appendChild(box);
      row.appendChild(summary);
      row.addEventListener("click", (e) => {
        e.stopPropagation();
        onReminderTap(item.id, item.checked);
      });
      container.appendChild(row);
    }
  }

  async function onReminderTap(id, currentlyChecked) {
    const item = state.reminders && state.reminders.items.find((r) => r.id === id);
    if (item) item.checked = !currentlyChecked;
    renderReminders();
    try {
      await fetch(`/api/calendar/reminders/${encodeURIComponent(id)}/check`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ checked: !currentlyChecked }),
      });
    } catch (e) {
      // next poll reconciles if this silently failed
    }
  }

  async function refreshReminders() {
    try {
      const res = await fetch("/api/calendar/reminders");
      state.reminders = await res.json();
    } catch (e) {
      state.reminders = state.reminders || { configured: false, items: [] };
    }
    renderReminders();
  }

  // ---------- devices: room-card + individual-card rendering ----------

  function roomStatus(devices) {
    const online = devices.filter((d) => d.online);
    if (online.length === 0) return "offline";
    const onCount = online.filter((d) => d.on).length;
    if (onCount === online.length) return "on";
    if (onCount === 0) return "off";
    return "mixed";
  }

  // Any device with a room becomes part of that room's card (even alone);
  // only a device with no room at all renders as its own individual card.
  function computeDashboardItems(devicesMap) {
    const list = [...devicesMap.values()];
    const items = [];
    const seenRooms = new Set();
    for (const d of list) {
      if (d.room) {
        if (seenRooms.has(d.room)) continue;
        seenRooms.add(d.room);
        items.push({ type: "room", room: d.room, devices: list.filter((x) => x.room === d.room) });
      } else {
        items.push({ type: "device", device: d });
      }
    }
    return items;
  }

  function buildDeviceCard(d) {
    const pending = state.pending.has(d.id);
    const btn = document.createElement("button");
    btn.className = "device-card";
    btn.dataset.id = d.id;

    if (pending) {
      btn.classList.add("pending");
      btn.disabled = true;
    } else if (!d.online) {
      btn.classList.add("offline");
      btn.disabled = true;
    } else {
      if (d.on) btn.classList.add("on");
      btn.addEventListener("click", () => onDeviceTap(d.id));
    }

    const nameEl = document.createElement("span");
    nameEl.className = "device-name";
    nameEl.textContent = d.name.toUpperCase();

    const statusEl = document.createElement("span");
    statusEl.className = "device-status";
    if (pending) {
      statusEl.textContent = "...";
    } else if (!d.online) {
      statusEl.textContent = "OFFLINE";
    } else if (d.on) {
      statusEl.textContent = "● ON";
    } else {
      statusEl.textContent = "○ OFF";
    }

    btn.appendChild(nameEl);
    btn.appendChild(statusEl);
    return btn;
  }

  function buildRoomCard(room, devices) {
    const status = roomStatus(devices);
    const pending = devices.some((d) => state.pending.has(d.id));

    // A <div>, not a <button>: it needs a genuinely nested, independently
    // tappable disclosure button, and a <button> can't contain a <button>.
    const card = document.createElement("div");
    card.className = "device-card room";
    card.setAttribute("role", "button");
    card.dataset.room = room;

    if (pending) {
      card.classList.add("pending");
    } else if (status === "offline") {
      card.classList.add("offline");
    } else {
      if (status === "on") card.classList.add("on");
      card.addEventListener("click", () => onRoomTap(room));
    }

    const disclosure = document.createElement("button");
    disclosure.type = "button";
    disclosure.className = "room-disclosure";
    disclosure.textContent = "▸";
    disclosure.setAttribute("aria-label", `${room} devices`);
    disclosure.addEventListener("click", (e) => {
      e.stopPropagation();
      openRoomDetail(room);
    });

    const nameEl = document.createElement("span");
    nameEl.className = "device-name";
    nameEl.textContent = room.toUpperCase();

    const statusEl = document.createElement("span");
    statusEl.className = "device-status";
    if (pending) {
      statusEl.textContent = "...";
    } else if (status === "offline") {
      statusEl.textContent = "OFFLINE";
    } else if (status === "on") {
      statusEl.textContent = "● ON";
    } else if (status === "mixed") {
      statusEl.textContent = "◐ MIXED";
    } else {
      statusEl.textContent = "○ OFF";
    }

    card.appendChild(disclosure);
    card.appendChild(nameEl);
    card.appendChild(statusEl);
    return card;
  }

  function buildAddTile() {
    const btn = document.createElement("button");
    btn.className = "device-card add";
    btn.type = "button";

    const icon = document.createElement("span");
    icon.className = "device-add-icon";
    icon.textContent = "+";

    const label = document.createElement("span");
    label.className = "device-add-label";
    label.textContent = "ADD DEVICE";

    btn.appendChild(icon);
    btn.appendChild(label);
    btn.addEventListener("click", openManageView);
    return btn;
  }

  function renderDevices() {
    const container = document.getElementById("devices-container");
    container.innerHTML = "";

    const grid = document.createElement("div");
    grid.className = "device-grid";
    container.appendChild(grid);

    for (const item of computeDashboardItems(state.devices)) {
      if (item.type === "room") {
        grid.appendChild(buildRoomCard(item.room, item.devices));
      } else {
        grid.appendChild(buildDeviceCard(item.device));
      }
    }
    grid.appendChild(buildAddTile());
  }

  function renderDeviceViews() {
    renderDevices();
    if (currentRoomDetail) renderRoomDetail();
    if (!document.getElementById("manage-view").hidden) renderManageList();
  }

  async function onDeviceTap(id) {
    state.pending.add(id);
    renderDeviceViews();
    try {
      const res = await fetch(`/api/devices/${id}/toggle`, { method: "POST" });
      if (res.ok) {
        state.devices.set(id, await res.json());
      }
    } catch (e) {
      // leave prior state; the next poll reconciles reality
    } finally {
      state.pending.delete(id);
      renderDeviceViews();
    }
  }

  async function onRoomTap(room) {
    const ids = [...state.devices.values()].filter((d) => d.room === room).map((d) => d.id);
    for (const id of ids) state.pending.add(id);
    renderDeviceViews();
    try {
      const res = await fetch(`/api/rooms/${encodeURIComponent(room)}/toggle`, { method: "POST" });
      if (res.ok) {
        const updated = await res.json();
        for (const d of updated) state.devices.set(d.id, d);
      }
    } catch (e) {
      // leave prior state; the next poll reconciles reality
    } finally {
      for (const id of ids) state.pending.delete(id);
      renderDeviceViews();
    }
  }

  async function refreshDevices() {
    try {
      const res = await fetch("/api/devices");
      const devices = await res.json();
      const seen = new Set();
      for (const d of devices) {
        seen.add(d.id);
        if (!state.pending.has(d.id)) {
          state.devices.set(d.id, d);
        }
      }
      for (const id of [...state.devices.keys()]) {
        if (!seen.has(id) && !state.pending.has(id)) {
          state.devices.delete(id);
        }
      }
      renderDeviceViews();
    } catch (e) {
      // backend unreachable; keep showing the last known device states
    }
  }

  // ---------- room detail (drill into one room's individual devices) ----------

  function renderRoomDetail() {
    const grid = document.getElementById("room-detail-grid");
    grid.innerHTML = "";
    const devices = [...state.devices.values()].filter((d) => d.room === currentRoomDetail);
    for (const d of devices) {
      grid.appendChild(buildDeviceCard(d));
    }
  }

  function openRoomDetail(room) {
    currentRoomDetail = room;
    document.getElementById("room-detail-title").textContent = room.toUpperCase();
    document.getElementById("room-detail-view").hidden = false;
    renderRoomDetail();
  }

  function closeRoomDetail() {
    document.getElementById("room-detail-view").hidden = true;
    currentRoomDetail = null;
    refreshDevices();
  }

  // ---------- manage devices (add / edit / remove) ----------

  let removeConfirmId = null;
  let removeConfirmTimeout = null;
  let editingDeviceId = null;
  let editingDeviceType = "tuya";
  let formRequestId = 0;
  let formSaving = false;

  function setManageMessage(text, isError) {
    const el = document.getElementById("manage-message");
    el.textContent = text || "";
    el.classList.toggle("error", !!isError);
  }

  function setFormMessage(text, isError) {
    const el = document.getElementById("form-message");
    el.textContent = text || "";
    el.classList.toggle("error", !!isError);
  }

  function resetAddForm() {
    formRequestId += 1;
    editingDeviceId = null;
    editingDeviceType = "tuya";
    document.getElementById("add-device-form").reset();
    document.querySelector(".tuya-fields").hidden = false;
    document.getElementById("device-form-title").textContent = "Add Device";
    setFormMessage("");
  }

  function showAddForm() {
    if (formSaving) return;
    resetAddForm();
    document.getElementById("manage-add-toggle").hidden = true;
    document.getElementById("add-device-form").hidden = false;
  }

  function hideAddForm() {
    formRequestId += 1;
    editingDeviceId = null;
    document.getElementById("add-device-form").hidden = true;
    document.getElementById("manage-add-toggle").hidden = false;
  }

  async function showEditForm(id) {
    if (formSaving) return;
    hideAddForm();
    const requestId = formRequestId;
    setManageMessage("LOADING DEVICE…");
    try {
      const res = await fetch(`/api/devices/${encodeURIComponent(id)}/config`);
      if (requestId !== formRequestId) return;
      if (!res.ok) {
        setManageMessage("COULD NOT LOAD DEVICE DETAILS", true);
        return;
      }
      const config = await res.json();
      if (requestId !== formRequestId) return;
      resetAddForm();
      editingDeviceId = id;
      editingDeviceType = config.type;
      document.getElementById("device-form-title").textContent = "Edit Device";
      document.getElementById("field-name").value = config.name;
      document.getElementById("field-room").value = config.room || "";
      document.querySelector(".tuya-fields").hidden = config.type !== "tuya";
      for (const [field, key] of [["dev-id", "dev_id"], ["address", "address"], ["key-env", "local_key_env"], ["version", "version"], ["switch-dps", "switch_dps"]]) {
        document.getElementById(`field-${field}`).value = config[key] ?? "";
      }
      document.getElementById("manage-add-toggle").hidden = true;
      const form = document.getElementById("add-device-form");
      form.hidden = false;
      form.scrollIntoView({ block: "nearest" });
      document.getElementById("field-name").focus({ preventScroll: true });
      setManageMessage("");
    } catch (e) {
      if (requestId === formRequestId) setManageMessage("COULD NOT REACH BEAN — TRY AGAIN", true);
    }
  }

  function renderManageList() {
    const list = document.getElementById("manage-list");
    list.innerHTML = "";
    const devices = [...state.devices.values()];

    if (devices.length === 0) {
      const empty = document.createElement("div");
      empty.className = "manage-empty";
      empty.textContent = "NO DEVICES CONFIGURED";
      list.appendChild(empty);
      return;
    }

    for (const d of devices) {
      const row = document.createElement("div");
      row.className = "manage-device-row";

      const info = document.createElement("div");
      info.className = "manage-device-info";
      const name = document.createElement("div");
      name.className = "manage-device-name";
      name.textContent = d.name.toUpperCase();
      const room = document.createElement("div");
      room.className = "manage-device-room";
      room.textContent = d.room ? d.room : "NO ROOM";
      info.appendChild(name);
      info.appendChild(room);
      if (!d.online && d.error) {
        const diagnostic = document.createElement("div");
        diagnostic.className = "form-message error";
        diagnostic.textContent = d.error;
        info.appendChild(diagnostic);
      }

      const removeBtn = document.createElement("button");
      removeBtn.type = "button";
      removeBtn.className = "manage-remove-btn";
      const confirming = removeConfirmId === d.id;
      removeBtn.textContent = confirming ? "CONFIRM?" : "REMOVE";
      removeBtn.classList.toggle("confirm", confirming);
      removeBtn.addEventListener("click", () => onRemoveTap(d.id));
      removeBtn.disabled = formSaving;

      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "manage-edit-btn";
      editBtn.textContent = "EDIT";
      editBtn.setAttribute("aria-label", `Edit ${d.name}`);
      editBtn.disabled = formSaving;
      editBtn.addEventListener("click", () => showEditForm(d.id));

      const actions = document.createElement("div");
      actions.className = "manage-device-actions";
      actions.appendChild(editBtn);
      actions.appendChild(removeBtn);

      row.appendChild(info);
      row.appendChild(actions);
      list.appendChild(row);
    }
  }

  function onRemoveTap(id) {
    if (formSaving) return;
    if (removeConfirmId === id) {
      clearTimeout(removeConfirmTimeout);
      removeConfirmId = null;
      deleteDevice(id);
      return;
    }
    removeConfirmId = id;
    renderManageList();
    clearTimeout(removeConfirmTimeout);
    removeConfirmTimeout = setTimeout(() => {
      removeConfirmId = null;
      renderManageList();
    }, REMOVE_CONFIRM_MS);
  }

  async function deleteDevice(id) {
    try {
      const res = await fetch(`/api/devices/${id}`, { method: "DELETE" });
      if (!res.ok && res.status !== 404) {
        setManageMessage("COULD NOT REMOVE DEVICE", true);
        return;
      }
    } catch (e) {
      setManageMessage("COULD NOT REACH BEAN — TRY AGAIN", true);
      return;
    }
    state.devices.delete(id);
    if (editingDeviceId === id) hideAddForm();
    setManageMessage("");
    renderManageList();
  }

  async function onAddDeviceSubmit(event) {
    event.preventDefault();
    if (formSaving) return;
    const name = document.getElementById("field-name").value.trim();
    const room = document.getElementById("field-room").value.trim();

    if (!name) {
      setFormMessage("NAME IS REQUIRED", true);
      return;
    }

    const editId = editingDeviceId;
    const payload = { name, room: room || null };
    if (editId === null) payload.type = "tuya";

    if (editingDeviceType === "tuya") {
      const devId = document.getElementById("field-dev-id").value.trim();
      const address = document.getElementById("field-address").value.trim();
      const keyEnv = document.getElementById("field-key-env").value.trim();
      const version = Number(document.getElementById("field-version").value);
      const switchDps = Number(document.getElementById("field-switch-dps").value);
      if (!devId || !address || !/^BEAN_TUYA_KEY_[A-Z0-9_]+$/.test(keyEnv)) {
        setFormMessage("ENTER DEVICE ID, LAN IP, AND KEY VARIABLE FROM DISCOVERY", true);
        return;
      }
      if (![3.1, 3.2, 3.3, 3.4, 3.5].includes(version) || !Number.isInteger(switchDps) || switchDps < 1 || switchDps > 255) {
        setFormMessage("CHECK PROTOCOL VERSION AND POWER DATAPOINT", true);
        return;
      }
      Object.assign(payload, { dev_id: devId, address, local_key_env: keyEnv, version, switch_dps: switchDps });
    }

    setFormMessage("SAVING…");
    formSaving = true;
    for (const id of ["form-save", "form-cancel", "manage-close"]) document.getElementById(id).disabled = true;
    renderManageList();
    try {
      const res = await fetch(editId === null ? "/api/devices" : `/api/devices/${encodeURIComponent(editId)}`, {
        method: editId === null ? "POST" : "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        const detail = typeof body.detail === "string" ? body.detail : "CHECK DEVICE DETAILS";
        setFormMessage(detail.toUpperCase(), true);
        return;
      }
      const created = await res.json();
      state.devices.set(created.id, created);
      hideAddForm();
      setManageMessage(
        created.online
          ? `${editId === null ? "ADDED" : "UPDATED"} "${created.name.toUpperCase()}" — ONLINE`
          : `${editId === null ? "ADDED" : "UPDATED"} "${created.name.toUpperCase()}" — OFFLINE, CHECK DETAILS`
      );
      renderManageList();
    } catch (e) {
      setFormMessage("COULD NOT REACH BEAN — TRY AGAIN", true);
    } finally {
      formSaving = false;
      for (const id of ["form-save", "form-cancel", "manage-close"]) document.getElementById(id).disabled = false;
      renderDeviceViews();
    }
  }

  function openManageView() {
    document.getElementById("settings-view").hidden = true;
    document.getElementById("manage-view").hidden = false;
    hideAddForm();
    setManageMessage("");
    renderManageList();
  }

  function closeManageView() {
    if (formSaving) return;
    hideAddForm();
    document.getElementById("manage-view").hidden = true;
    refreshDevices();
  }

  function initManageView() {
    document.getElementById("manage-close").addEventListener("click", closeManageView);
    document.getElementById("manage-add-toggle").addEventListener("click", showAddForm);
    document.getElementById("form-cancel").addEventListener("click", hideAddForm);
    document.getElementById("add-device-form").addEventListener("submit", onAddDeviceSubmit);
  }

  // ---------- settings launcher ----------

  function openSettings() {
    document.getElementById("settings-view").hidden = false;
  }

  function closeSettings() {
    document.getElementById("settings-view").hidden = true;
  }

  function initSettings() {
    document.getElementById("settings-trigger").addEventListener("click", openSettings);
    document.getElementById("settings-close").addEventListener("click", closeSettings);
    document.getElementById("settings-devices").addEventListener("click", openManageView);
    document.getElementById("settings-calendars").addEventListener("click", openManageCalendarsView);
  }

  // ---------- manage calendars (category / priority / event pins) ----------

  let calendarAssignments = new Map(); // calendar_id -> {category, priority}

  function setCalendarsMessage(text, isError) {
    const el = document.getElementById("calendars-message");
    el.textContent = text || "";
    el.classList.toggle("error", !!isError);
  }

  function buildCalendarRow(cal) {
    const row = document.createElement("div");
    row.className = "calendar-row";

    const name = document.createElement("div");
    name.className = "calendar-row-name";
    name.textContent = cal.summary;
    row.appendChild(name);

    const toggle = document.createElement("div");
    toggle.className = "category-toggle";
    const categories = [
      ["none", "NONE"],
      ["events", "EVENTS"],
      ["reminders", "REMINDERS"],
    ];
    const current = calendarAssignments.get(cal.id);

    const priorityRow = document.createElement("div");
    priorityRow.className = "priority-row";
    const priorityLabel = document.createElement("label");
    priorityLabel.textContent = "PRIORITY";
    const priorityInput = document.createElement("input");
    priorityInput.type = "number";
    priorityInput.min = "1";
    priorityInput.value = current.priority != null ? current.priority : 1;
    priorityInput.addEventListener("change", () => {
      calendarAssignments.set(cal.id, { ...calendarAssignments.get(cal.id), priority: parseInt(priorityInput.value, 10) || 1 });
    });
    priorityRow.appendChild(priorityLabel);
    priorityRow.appendChild(priorityInput);
    priorityRow.hidden = current.category !== "events";

    for (const [value, label] of categories) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.textContent = label;
      btn.classList.toggle("active", current.category === value);
      btn.addEventListener("click", () => {
        calendarAssignments.set(cal.id, { ...calendarAssignments.get(cal.id), category: value });
        for (const sibling of toggle.children) sibling.classList.remove("active");
        btn.classList.add("active");
        priorityRow.hidden = value !== "events";
      });
      toggle.appendChild(btn);
    }

    row.appendChild(toggle);
    row.appendChild(priorityRow);
    return row;
  }

  function renderCalendarsList(calendars) {
    const list = document.getElementById("calendars-list");
    list.innerHTML = "";
    calendarAssignments = new Map(
      calendars.map((c) => [c.id, { category: c.category, priority: c.priority }])
    );
    for (const cal of calendars) {
      list.appendChild(buildCalendarRow(cal));
    }
  }

  async function onCalendarsSave() {
    const assignments = [...calendarAssignments.entries()].map(([calendar_id, v]) => ({
      calendar_id,
      category: v.category,
      priority: v.category === "events" ? v.priority || 1 : null,
    }));
    setCalendarsMessage("SAVING…");
    try {
      const res = await fetch("/api/calendar/calendars", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(assignments),
      });
      if (!res.ok) {
        setCalendarsMessage("COULD NOT SAVE", true);
        return;
      }
      setCalendarsMessage("SAVED");
      refreshCalendar();
      refreshReminders();
      loadUpcomingEvents();
    } catch (e) {
      setCalendarsMessage("COULD NOT REACH BEAN — TRY AGAIN", true);
    }
  }

  function buildUpcomingEventRow(ev) {
    const row = document.createElement("div");
    row.className = "upcoming-event-row";

    const name = document.createElement("div");
    name.className = "upcoming-event-name";
    name.textContent = ev.summary;

    const meta = document.createElement("div");
    meta.className = "upcoming-event-meta";
    meta.textContent = ev.all_day ? "ALL DAY" : formatClockTime(new Date(ev.start_iso), state.timezone);

    const priorityRow = document.createElement("div");
    priorityRow.className = "priority-row";
    const label = document.createElement("label");
    label.textContent = "PRIORITY OVERRIDE";
    const input = document.createElement("input");
    input.type = "number";
    input.min = "0";
    input.placeholder = "AUTO";
    if (ev.priority != null) input.value = ev.priority;
    input.addEventListener("change", async () => {
      const value = input.value.trim() === "" ? null : parseInt(input.value, 10);
      try {
        await fetch(`/api/calendar/events/${encodeURIComponent(ev.id)}/priority`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ priority: value }),
        });
        refreshCalendar();
      } catch (e) {
        // leave the field as typed; next load reflects actual saved state
      }
    });
    priorityRow.appendChild(label);
    priorityRow.appendChild(input);

    row.appendChild(name);
    row.appendChild(meta);
    row.appendChild(priorityRow);
    return row;
  }

  async function loadUpcomingEvents() {
    const list = document.getElementById("upcoming-events-list");
    try {
      const res = await fetch("/api/calendar/upcoming");
      const events = await res.json();
      list.innerHTML = "";
      if (events.length === 0) {
        const empty = document.createElement("div");
        empty.className = "manage-empty";
        empty.textContent = "NO UPCOMING EVENTS";
        list.appendChild(empty);
        return;
      }
      for (const ev of events) {
        list.appendChild(buildUpcomingEventRow(ev));
      }
    } catch (e) {
      list.innerHTML = "";
      const empty = document.createElement("div");
      empty.className = "manage-empty";
      empty.textContent = "COULD NOT LOAD EVENTS";
      list.appendChild(empty);
    }
  }

  async function openManageCalendarsView() {
    document.getElementById("settings-view").hidden = true;
    document.getElementById("manage-calendars-view").hidden = false;
    setCalendarsMessage("");
    const list = document.getElementById("calendars-list");
    list.innerHTML = "LOADING…";
    try {
      const res = await fetch("/api/calendar/calendars");
      const calendars = await res.json();
      renderCalendarsList(calendars);
    } catch (e) {
      list.textContent = "COULD NOT LOAD CALENDARS";
    }
  }

  function closeManageCalendarsView() {
    document.getElementById("manage-calendars-view").hidden = true;
  }

  function initManageCalendarsView() {
    document.getElementById("calendars-close").addEventListener("click", closeManageCalendarsView);
    document.getElementById("calendars-save").addEventListener("click", onCalendarsSave);
  }

  // ---------- optional text assistant ----------

  let assistantBusy = false;
  let assistantViewVersion = 0;
  let assistantVoice = null;
  let assistantWake = null;

  function closeAssistant() {
    assistantViewVersion += 1;
    assistantVoice?.cancel();
    if (assistantVoice) assistantVoice.hint.textContent = "Tap TALK to begin a new recording.";
    document.getElementById("assistant-panel").hidden = true;
    document.getElementById("assistant-response").textContent = "Ask about time, weather, your schedule, or a device.";
    document.getElementById("assistant-choices").replaceChildren();
    document.getElementById("assistant-input").value = "";
    document.getElementById("bean-mascot").setAttribute("aria-expanded", "false");
    // Closing does not cancel or undo an already submitted device command.
  }

  function openAssistant() {
    const panel = document.getElementById("assistant-panel");
    if (!panel.hidden) {
      closeAssistant();
      return;
    }
    showAssistant();
  }

  function showAssistant(focusInput = true) {
    document.getElementById("assistant-panel").hidden = false;
    document.getElementById("bean-mascot").setAttribute("aria-expanded", "true");
    if (focusInput) document.getElementById("assistant-input").focus({ preventScroll: true });
  }

  async function sendAssistantMessage(message) {
    if (assistantBusy || assistantVoice?.busy || !message.trim()) return;
    assistantVoice?.cancel();
    assistantBusy = true;
    const viewVersion = assistantViewVersion;
    const status = document.getElementById("assistant-state");
    const output = document.getElementById("assistant-response");
    const choices = document.getElementById("assistant-choices");
    choices.replaceChildren();
    status.textContent = "BEAN / PROCESSING";
    output.textContent = "Working…";
    document.getElementById("assistant-send").disabled = true;
    const controller = new AbortController();
    const deadline = setTimeout(() => controller.abort(), 75000);
    try {
      const response = await fetch("/api/assistant/v1/message", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message }), signal: controller.signal,
      });
      if (!response.ok) throw new Error("Assistant unavailable");
      const result = await response.json();
      if (viewVersion !== assistantViewVersion) return;
      output.textContent = result.text;
      status.textContent = result.status === "error" ? "BEAN / ERROR" : "BEAN / READY";
      for (const choice of result.choices || []) {
        const button = document.createElement("button");
        button.type = "button";
        button.textContent = choice.label;
        button.addEventListener("click", () => sendAssistantMessage(choice.message));
        choices.appendChild(button);
      }
      document.getElementById("assistant-input").value = "";
      if (assistantVoice) await assistantVoice.speak(result.text);
    } catch (error) {
      if (viewVersion !== assistantViewVersion) return;
      status.textContent = "BEAN / ERROR";
      output.textContent = "I couldn't confirm a response. If you changed a device, check its state before trying again.";
    } finally {
      clearTimeout(deadline);
      assistantBusy = false;
      document.getElementById("assistant-send").disabled = false;
      if (viewVersion !== assistantViewVersion) status.textContent = "BEAN / READY";
      if (status.textContent === "BEAN / PROCESSING") status.textContent = "BEAN / READY";
      assistantWake?.resume({ immediate: !!assistantVoice?.audio });
      refreshDevices();
    }
  }

  async function initAssistant() {
    let config;
    try {
      const response = await fetch("/api/assistant/v1/status", { cache: "no-store" });
      if (!response.ok) return;
      config = await response.json();
      if (!config.enabled) return;
    } catch (error) {
      return; // V1 remains fully usable without the optional assistant.
    }
    if (typeof BeanVoice !== "undefined") {
      assistantVoice = new BeanVoice({
        onState: (state) => {
          if (!assistantBusy || state !== "READY") document.getElementById("assistant-state").textContent = `BEAN / ${state}`;
          if (state === "READY") assistantWake?.resume();
        },
        canRecord: () => !assistantBusy,
        onTranscript: (text) => {
          document.getElementById("assistant-input").value = text;
          return sendAssistantMessage(text);
        },
      });
      assistantVoice.init(config.voice);
      if (typeof BeanWake !== "undefined") {
        assistantWake = new BeanWake({
          // Reply playback is interruptible; command capture/processing is not.
          canListen: () => !assistantBusy && !assistantVoice.busy && !assistantVoice.recording && !assistantVoice.controller && !document.querySelector(".overlay-view:not([hidden])"),
          onWake: () => {
            showAssistant(false);
            // start() cancels any playing reply before acquiring the microphone.
            assistantVoice.start();
          },
        });
        assistantWake.init(config.voice);
        document.getElementById("assistant-stop-voice").addEventListener("click", () => assistantWake.disable());
      }
    }
    const mascot = document.getElementById("bean-mascot");
    mascot.classList.add("assistant-enabled");
    mascot.setAttribute("role", "button");
    mascot.setAttribute("tabindex", "0");
    mascot.setAttribute("aria-label", "Open Bean assistant");
    mascot.setAttribute("aria-controls", "assistant-panel");
    mascot.setAttribute("aria-expanded", "false");
    mascot.addEventListener("click", openAssistant);
    mascot.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        openAssistant();
      }
    });
    document.getElementById("assistant-close").addEventListener("click", closeAssistant);
    document.getElementById("settings-trigger").addEventListener("click", closeAssistant);
    document.getElementById("assistant-panel").addEventListener("keydown", (event) => {
      if (event.key === "Escape") closeAssistant();
    });
    document.getElementById("assistant-form").addEventListener("submit", (event) => {
      event.preventDefault();
      sendAssistantMessage(document.getElementById("assistant-input").value);
    });
    for (const button of document.querySelectorAll(".assistant-examples button")) {
      button.addEventListener("click", () => sendAssistantMessage(button.dataset.message));
    }
  }

  // ---------- boot ----------

  async function init() {
    initPageSwipe();
    initManageView();
    initSettings();
    initManageCalendarsView();
    initAssistant();
    document.getElementById("room-detail-close").addEventListener("click", closeRoomDetail);
    goToPage(PAGE_HOME);

    await refreshMeta();
    renderClock();
    await Promise.all([
      refreshWeather(),
      refreshCalendar(),
      refreshReminders(),
      refreshDevices(),
      loadUpcomingEvents(),
    ]);

    setInterval(renderClock, 1000);
    setInterval(refreshMeta, META_RESYNC_MS);
    setInterval(refreshWeather, WEATHER_POLL_MS);
    setInterval(refreshCalendar, CALENDAR_POLL_MS);
    setInterval(refreshReminders, REMINDERS_POLL_MS);
    setInterval(renderNext, COUNTDOWN_TICK_MS);
    setInterval(refreshDevices, DEVICE_POLL_MS);
    setInterval(loadUpcomingEvents, CALENDAR_POLL_MS);
  }

  init();
})();
