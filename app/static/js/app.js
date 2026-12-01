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
    devicePollMs: DEVICE_POLL_MS,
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
      state.devicePollMs = Number.isFinite(meta.device_poll_ms)
        ? Math.max(1000, Math.min(DEVICE_POLL_MS, meta.device_poll_ms))
        : DEVICE_POLL_MS;
    } catch (e) {
      // keep previous sync; the clock just drifts slightly until the next try
    }
    renderClock();
  }

  // ---------- weather ----------

  function renderWeather() {
    const tempEl = document.getElementById("weather-temp");
    const condEl = document.getElementById("weather-condition");
    const hiloEl = document.getElementById("weather-hilo");
    const w = state.weather;
    if (!w || !w.available) {
      tempEl.textContent = "--°";
      condEl.textContent = "WEATHER UNAVAILABLE";
      hiloEl.textContent = "";
      return;
    }
    tempEl.textContent = `${Math.round(w.temperature)}°`;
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
        acceptDeviceState(await res.json());
      }
    } catch (e) {
      // leave prior state; the next poll reconciles reality
    } finally {
      state.deviceMutation = (state.deviceMutation || 0) + 1;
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
        for (const d of updated) acceptDeviceState(d);
      }
    } catch (e) {
      // leave prior state; the next poll reconciles reality
    } finally {
      state.deviceMutation = (state.deviceMutation || 0) + 1;
      for (const id of ids) state.pending.delete(id);
      renderDeviceViews();
    }
  }

  async function refreshDevices() {
    const mutation = state.deviceMutation || 0;
    const sequence = state.devicePollSequence = (state.devicePollSequence || 0) + 1;
    try {
      const res = await fetch("/api/devices");
      if (!res.ok) return;
      const devices = await res.json();
      if (sequence !== state.devicePollSequence || mutation !== (state.deviceMutation || 0)) return;
      const revision = Number(res.headers?.get("X-Bean-Revision") || 0);
      const epoch = res.headers?.get("X-Bean-Epoch");
      const seen = new Set();
      for (const d of devices) {
        seen.add(d.id);
        if (!state.pending.has(d.id)) {
          acceptDeviceState(d);
        }
      }
      for (const id of [...state.devices.keys()]) {
        const current = state.devices.get(id);
        if (!seen.has(id) && !state.pending.has(id) && !(current.epoch === epoch && current.revision > revision)) {
          state.devices.delete(id);
        }
      }
      renderDeviceViews();
    } catch (e) {
      // backend unreachable; keep showing the last known device states
    }
  }

  function acceptDeviceState(device) {
    const current = state.devices.get(device.id);
    if (current?.epoch && current.epoch === device.epoch && current.revision > device.revision) return;
    state.devices.set(device.id, device);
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
  let discoveredDevices = [];
  let discoveryRequestId = 0;
  let discoveryPollTimer = null;
  let discoveryPollId = 0;
  let discoveryBusy = false;
  const connectionChecks = new Set();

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
    document.getElementById("device-discovery-picker").hidden = false;
    setFormMessage("");
  }

  async function showAddForm() {
    if (formSaving) return;
    resetAddForm();
    document.getElementById("manage-add-toggle").hidden = true;
    document.getElementById("add-device-form").hidden = false;
    const loaded = await loadDiscoveredDevices();
    if (loaded && editingDeviceId === null && !document.getElementById("add-device-form").hidden) await pollDiscovery();
  }

  async function loadDiscoveredDevices() {
    const requestId = formRequestId;
    const discoveryId = ++discoveryRequestId;
    const select = document.getElementById("discovered-device");
    const message = document.getElementById("discovery-message");
    message.textContent = "Loading discovery results…";
    try {
      const response = await fetch("/api/device-setup/discovered");
      if (!response.ok) throw new Error("unavailable");
      const data = await response.json();
      if (requestId !== formRequestId || discoveryId !== discoveryRequestId || editingDeviceId !== null) return;
      discoveredDevices = data.devices;
      document.getElementById("discovery-start").disabled = !data.available || discoveryBusy;
      document.getElementById("discovery-reload").disabled = !data.available || discoveryBusy;
      select.innerHTML = "";
      const manual = document.createElement("option");
      manual.value = "";
      manual.textContent = "Enter details manually";
      select.appendChild(manual);
      for (const [index, device] of discoveredDevices.entries()) {
        const option = document.createElement("option");
        option.value = String(index);
        option.textContent = `${device.name} · ${device.address}${device.configured_id ? " · saved — edit" : ""}`;
        select.appendChild(option);
      }
      const scanned = data.discovered_at ? new Date(data.discovered_at).toLocaleString() : "";
      message.textContent = !data.available ? "Physical-device setup is unavailable in the simulated demo." :
        discoveredDevices.length ? `Last discovery: ${scanned}. Choose a device, then verify its name and room.` :
        "No discovery results yet. Follow the first-time setup steps below, or enter details manually.";
      return true;
    } catch (error) {
      if (requestId === formRequestId && discoveryId === discoveryRequestId) message.textContent = "Could not load discovery results. Retry, or enter the connection details manually.";
    }
  }

  async function selectDiscoveredDevice() {
    const value = document.getElementById("discovered-device").value;
    if (value === "" || formSaving) return;
    const device = discoveredDevices[Number(value)];
    if (!device) return;
    if (device.configured_id) {
      await showEditForm(device.configured_id);
      return;
    }
    document.getElementById("field-name").value = device.name;
    for (const [field, key] of [["dev-id", "dev_id"], ["address", "address"], ["key-env", "local_key_env"], ["version", "version"], ["switch-dps", "switch_dps"]]) {
      document.getElementById(`field-${field}`).value = device[key];
    }
    document.getElementById("discovery-message").textContent = device.key_available ?
      "Connection details filled in. Verify the power datapoint for your model (often 1 or 20), then save and check." :
      "Bean has not loaded this device's key. Tap RELOAD DISCOVERY RESULTS to load saved devices and keys without restarting.";
    document.getElementById("field-room").focus();
  }

  async function reloadDiscoveredDevices() {
    if (discoveryBusy || formSaving) return;
    const requestId = formRequestId;
    const button = document.getElementById("discovery-reload");
    button.disabled = true;
    document.getElementById("discovery-message").textContent = "Loading saved devices and encrypted keys…";
    try {
      const response = await fetch("/api/device-setup/import", { method: "POST" });
      const result = await response.json();
      if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Could not load saved devices.");
      state.deviceMutation = (state.deviceMutation || 0) + 1;
      await refreshDevices();
      if (requestId === formRequestId) await loadDiscoveredDevices();
    } catch (error) {
      if (requestId === formRequestId) document.getElementById("discovery-message").textContent = error.message;
    } finally {
      button.disabled = discoveryBusy;
    }
  }

  function showDiscoveryStatus(result) {
    discoveryBusy = ["starting", "waiting", "scanning", "saving"].includes(result.status);
    document.getElementById("discovery-start").disabled = discoveryBusy;
    document.getElementById("discovery-reload").disabled = discoveryBusy;
    document.getElementById("discovery-cancel").hidden = !discoveryBusy;
    const qr = document.getElementById("discovery-qr");
    qr.hidden = result.status !== "waiting";
    qr.src = result.status === "waiting" ? result.qr : "";
    const messages = {
      idle: "", starting: "Preparing Smart Life login…",
      waiting: "Scan this QR code with Smart Life and approve the login.",
      scanning: "Login approved. Scanning the local network…",
      saving: "Saving discovered devices and loading encrypted keys…",
      complete: `${result.count || 0} device(s) saved. Choose a device below to set its name and room.`,
      empty: "No usable devices found. Check the Smart Life account, device power, and Wi-Fi, then try again. Previous results have been kept.",
      cancelled: "Discovery cancelled.", error: result.message || "Discovery failed. Please try again.",
    };
    document.getElementById("discovery-progress").textContent = messages[result.status] || "";
  }

  async function pollDiscovery() {
    clearTimeout(discoveryPollTimer);
    const pollId = ++discoveryPollId;
    const requestId = formRequestId;
    try {
      const response = await fetch("/api/device-setup/discovery", { cache: "no-store" });
      if (response.status === 403) return;
      if (!response.ok) throw new Error("Could not read discovery status");
      const result = await response.json();
      if (pollId !== discoveryPollId || requestId !== formRequestId) return;
      showDiscoveryStatus(result);
      if (discoveryBusy) discoveryPollTimer = setTimeout(pollDiscovery, 1500);
      else if (result.status === "complete") {
        state.deviceMutation = (state.deviceMutation || 0) + 1;
        await refreshDevices();
        if (requestId === formRequestId) await loadDiscoveredDevices();
      }
    } catch (error) {
      if (pollId !== discoveryPollId || requestId !== formRequestId) return;
      document.getElementById("discovery-progress").textContent = "Connection interrupted; retrying discovery status…";
      discoveryPollTimer = setTimeout(pollDiscovery, 3000);
    }
  }

  async function startDiscovery() {
    if (discoveryBusy || formSaving) return;
    const userCode = document.getElementById("discovery-user-code").value.trim();
    if (!userCode) {
      document.getElementById("discovery-progress").textContent = "Enter the User Code from Smart Life → Me → Settings → Account and Security.";
      return;
    }
    const requestId = formRequestId;
    clearTimeout(discoveryPollTimer);
    discoveryPollId += 1;
    showDiscoveryStatus({ status: "starting" });
    try {
      const response = await fetch("/api/device-setup/discovery", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ user_code: userCode, age: document.getElementById("discovery-age").value.trim() || null }),
      });
      const result = await response.json();
      if (requestId !== formRequestId) return;
      if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Could not start discovery.");
      document.getElementById("discovery-user-code").value = "";
      await pollDiscovery();
    } catch (error) {
      if (requestId === formRequestId) showDiscoveryStatus({ status: "error", message: error.message });
    }
  }

  async function cancelDiscovery() {
    clearTimeout(discoveryPollTimer);
    discoveryPollId += 1;
    const requestId = formRequestId;
    try {
      const response = await fetch("/api/device-setup/discovery", { method: "DELETE" });
      if (!response.ok) throw new Error("Could not cancel discovery. Reload its status and try again.");
      const result = await response.json();
      if (requestId === formRequestId) showDiscoveryStatus(result);
    } catch (error) {
      if (requestId === formRequestId) {
        document.getElementById("discovery-progress").textContent = error.message;
        discoveryPollTimer = setTimeout(pollDiscovery, 1500);
      }
    }
  }

  async function checkDeviceConnection(id) {
    if (connectionChecks.has(id) || formSaving) return;
    connectionChecks.add(id);
    renderManageList();
    setManageMessage("CHECKING CONNECTION — POWER WILL STAY UNCHANGED…");
    try {
      const response = await fetch(`/api/devices/${encodeURIComponent(id)}/check`, { method: "POST" });
      const result = await response.json();
      if (!response.ok) {
        setManageMessage(typeof result.detail === "string" ? result.detail : "CONNECTION CHECK FAILED", true);
        return;
      }
      // A removed entry must not be resurrected by a delayed check response.
      if (!state.devices.has(id)) return;
      acceptDeviceState(result);
      setManageMessage(result.online ? `${result.name} — CONNECTED` : `${result.name} — ${result.error || "OFFLINE. CHECK POWER AND WI-FI."}`, !result.online);
    } catch (error) {
      setManageMessage("COULD NOT REACH BEAN — TRY AGAIN", true);
    } finally {
      state.deviceMutation = (state.deviceMutation || 0) + 1;
      connectionChecks.delete(id);
      renderDeviceViews();
    }
  }

  function hideAddForm() {
    clearTimeout(discoveryPollTimer);
    discoveryPollId += 1;
    document.getElementById("discovery-qr").hidden = true;
    document.getElementById("discovery-qr").src = "";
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
      document.getElementById("device-discovery-picker").hidden = true;
      document.getElementById("field-name").value = config.name;
      document.getElementById("field-room").value = config.room || "";
      document.getElementById("field-category").value = config.category || "";
      document.getElementById("field-subtype").value = config.subtype || "";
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
      const connection = document.createElement("div");
      connection.className = "manage-device-connection";
      connection.textContent = d.online ? "CONNECTED" : "OFFLINE";
      info.appendChild(connection);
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
      const checkBtn = document.createElement("button");
      checkBtn.type = "button";
      checkBtn.className = "manage-check-btn";
      checkBtn.textContent = connectionChecks.has(d.id) ? "CHECKING…" : "CHECK";
      checkBtn.setAttribute("aria-label", `Check connection to ${d.name}`);
      checkBtn.disabled = formSaving || connectionChecks.has(d.id);
      checkBtn.addEventListener("click", () => checkDeviceConnection(d.id));
      actions.appendChild(checkBtn);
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
    state.deviceMutation = (state.deviceMutation || 0) + 1;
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
    payload.category = document.getElementById("field-category").value || null;
    payload.subtype = document.getElementById("field-subtype").value || null;
    if (payload.subtype && payload.category !== "light") {
      setFormMessage("SELECT LIGHT AS THE CATEGORY TO USE A LIGHT TYPE", true);
      return;
    }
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

    setFormMessage("SAVING AND CHECKING CONNECTION…");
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
      // Form saves are also a barrier against HTTP polls started before them.
      state.deviceMutation = (state.deviceMutation || 0) + 1;
      state.devices.set(created.id, created);
      hideAddForm();
      setManageMessage(
        created.online
          ? `${editId === null ? "ADDED" : "UPDATED"} "${created.name.toUpperCase()}" — ONLINE`
          : `SAVED "${created.name.toUpperCase()}" — ${created.error || "OFFLINE. CHECK POWER AND WI-FI, THEN TAP CHECK."}`,
        !created.online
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
    document.getElementById("discovery-reload").addEventListener("click", reloadDiscoveredDevices);
    document.getElementById("discovery-start").addEventListener("click", startDiscovery);
    document.getElementById("discovery-cancel").addEventListener("click", cancelDiscovery);
    document.getElementById("discovered-device").addEventListener("change", selectDiscoveredDevice);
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
    document.addEventListener("click", (event) => {
      const panel = document.getElementById("assistant-panel");
      if (!panel.hidden && !panel.contains(event.target) && !mascot.contains(event.target)) {
        closeAssistant();
      }
    }, true); // Capture also sees taps on controls that stop event propagation.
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
    let pollingDevices = false;
    setInterval(async () => {
      if (document.hidden || pollingDevices) return;
      pollingDevices = true;
      try { await refreshDevices(); }
      finally { pollingDevices = false; }
    }, state.devicePollMs);
    setInterval(loadUpcomingEvents, CALENDAR_POLL_MS);
  }

  init();
})();
