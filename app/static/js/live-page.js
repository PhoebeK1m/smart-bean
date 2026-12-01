(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const cards = new Map();
  const roomCards = new Map();
  const configuring = new Set();
  let connected = false, polling = false, sending = false, resetting = false;
  let requestSequence = 0, renderedSequence = 0;
  let latest;
  let submittingConflict = false, conflictIds = [];

  $("client").value = new URLSearchParams(location.search).get("client") === "B" ? "Window B" : "Window A";
  function identify() {
    const peer = $("client").value === "Window A" ? "B" : "A";
    $("open-peer").href = `/live.html?client=${peer}`;
    $("open-peer").textContent = `Open Window ${peer} ↗`;
    document.title = `Bean · ${$("client").value}`;
    history.replaceState(null, "", `/live.html?client=${peer === "B" ? "A" : "B"}`);
  }
  $("client").addEventListener("change", identify);
  identify();

  async function api(method, path, body) {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 45000);
    const sequence = ++requestSequence;
    try {
      const response = await fetch(path, {
        method, cache: "no-store", signal: controller.signal,
        headers: { "Content-Type": "application/json", "X-Bean-Client": $("client").value },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
      if (!response.ok) {
        const error = await response.json().catch(() => ({}));
        throw new Error(typeof error.detail === "string" ? error.detail : `Request failed (${response.status}).`);
      }
      const result = await response.json();
      // A late poll cannot overwrite a newer simulator setting or state response.
      if (path.startsWith("/api/demo/") && result.devices && sequence > renderedSequence) {
        renderedSequence = sequence;
        connected = true;
        render(result);
      }
      return result;
    } finally { clearTimeout(timeout); }
  }

  function node(tag, text, className) {
    const element = document.createElement(tag);
    if (text !== undefined) element.textContent = text;
    if (className) element.className = className;
    return element;
  }
  function message(text) { $("reply").textContent = text; }
  async function submit(target, action) {
    if (!connected) return;
    try {
      const record = await api("POST", "/api/commands", { ...target, action });
      message(`Accepted #${record.sequence}: ${action.toUpperCase()}. Follow its outcome in shared history.`);
      refresh();
    } catch (error) { message(`${error.message} A missing receipt does not mean the command was cancelled; inspect shared history before repeating it.`); }
  }
  function actions(target) {
    const container = node("div", undefined, "power-actions");
    for (const action of ["on", "off", "toggle"]) {
      const button = node("button", action.toUpperCase());
      button.type = "button";
      button.addEventListener("click", () => submit(target, action));
      container.append(button);
    }
    return container;
  }
  async function configure(id, body) {
    configuring.add(id);
    render(latest);
    try { await api("PATCH", `/api/demo/devices/${encodeURIComponent(id)}`, body); }
    catch (error) { message(error.message); }
    finally { configuring.delete(id); render(latest); refresh(); }
  }
  function makeCard(device) {
    const card = node("article", undefined, "simulator-device");
    card.dataset.device = device.id;
    card.setAttribute("aria-label", device.name);
    const heading = node("div", undefined, "device-heading");
    const name = node("strong", device.name);
    const power = node("span", undefined, "device-power");
    heading.append(name, power);
    const room = node("span", device.room || "No room", "device-room");
    const pending = node("span", undefined, "device-pending");
    const settings = node("div", undefined, "simulation-settings");
    const onlineLabel = node("label", undefined, "online-label");
    const online = node("input");
    online.type = "checkbox";
    online.setAttribute("aria-label", `${device.name} online`);
    online.addEventListener("change", () => configure(device.id, { online: online.checked }));
    onlineLabel.append(online, document.createTextNode(" Online"));
    const delayLabel = node("label", "Simulated write delay");
    const delay = node("select");
    delay.setAttribute("aria-label", `${device.name} delay`);
    for (const ms of [0, 200, 1000, 2000, 3000, 5000, 10000]) {
      const option = node("option", ms < 1000 ? `${ms} ms` : `${ms / 1000} seconds`);
      option.value = ms;
      delay.append(option);
    }
    delay.addEventListener("change", () => configure(device.id, { delay_ms: Number(delay.value) }));
    delayLabel.append(delay);
    settings.append(onlineLabel, delayLabel);
    card.append(heading, room, pending, actions({ device_ids: [device.id] }), settings);
    $("live-devices").append(card);
    const refs = { card, name, room, power, pending, online, delay };
    cards.set(device.id, refs);
    return refs;
  }

  function render(snapshot) {
    if (!snapshot) return;
    latest = snapshot;
    const active = snapshot.commands.filter((record) => ["queued", "running"].includes(record.status));
    $("connection").textContent = connected ? "Connected · shared state refreshes every 200 ms · simulation only" : "Connection lost. Controls paused; accepted commands may still finish. Reconnecting…";
    $("connection").className = connected ? "" : "failed";
    $("reset").disabled = !connected || resetting || active.length > 0 || configuring.size > 0;
    $("send").disabled = !connected || sending || resetting;
    $("send-conflict").disabled = !connected || submittingConflict || resetting || !snapshot.devices.some((device) => device.room);
    for (const device of snapshot.devices) {
      const refs = cards.get(device.id) || makeCard(device);
      const config = snapshot.simulation[device.id];
      const pending = active.filter((record) => record.device_ids.includes(device.id));
      refs.name.textContent = device.name;
      refs.room.textContent = device.room || "No room";
      refs.card.className = `simulator-device ${!device.online ? "offline" : device.on ? "on" : ""}`;
      refs.power.textContent = !device.online ? "OFFLINE" : device.on ? "ON" : "OFF";
      refs.pending.textContent = pending.length ? pending.map((record) => `#${record.sequence} ${record.status}`).join(" · ") : "No pending commands";
      if (!configuring.has(device.id)) { refs.online.checked = config.online; refs.delay.value = String(config.delay_ms); }
      refs.online.disabled = refs.delay.disabled = !connected || resetting || configuring.has(device.id) || pending.length > 0;
      for (const button of refs.card.querySelectorAll("button")) button.disabled = !connected || resetting;
    }
    const ids = new Set(snapshot.devices.map((device) => device.id));
    for (const [id, refs] of cards) if (!ids.has(id)) { refs.card.remove(); cards.delete(id); }
    const rooms = new Set(snapshot.devices.map((device) => device.room).filter(Boolean));
    if (JSON.stringify([...$("conflict-room").options].map((option) => option.value)) !== JSON.stringify([...rooms])) {
      const selected = $("conflict-room").value;
      $("conflict-room").replaceChildren(...[...rooms].map((room) => { const option = node("option", room); option.value = room; return option; }));
      if (rooms.has(selected)) $("conflict-room").value = selected;
    }
    for (const room of rooms) {
      if (!roomCards.has(room)) {
        const card = node("div", undefined, "room-control");
        card.dataset.room = room;
        card.setAttribute("aria-label", `${room} room`);
        card.append(node("strong", room), actions({ room }));
        $("rooms").append(card);
        roomCards.set(room, card);
      }
      for (const button of roomCards.get(room).querySelectorAll("button")) button.disabled = !connected || resetting;
    }
    for (const [room, card] of roomCards) if (!rooms.has(room)) { card.remove(); roomCards.delete(room); }
    $("activity").textContent = `${active.length} pending · ${snapshot.commands.length} records shown`;
    const rows = [];
    for (const record of [...snapshot.commands].reverse()) {
      const row = node("li");
      row.dataset.commandId = record.id;
      row.dataset.sequence = record.sequence;
      row.dataset.status = record.status;
      const title = node("div", undefined, "receipt-title");
      title.append(node("strong", `#${record.sequence} · ${record.source} · ${record.action.toUpperCase()} ${record.device_ids.join(", ")}`), node("span", record.status.toUpperCase(), `receipt-status ${record.status}`));
      const wait = ((record.started_at ?? record.finished_at ?? snapshot.now) - record.accepted_at) * 1000;
      const elapsed = record.started_at === null ? "not started" : `${Math.round(((record.finished_at ?? snapshot.now) - record.started_at) * 1000)} ms execution`;
      const start = record.started_at === null ? "" : ` · started +${(record.started_at - snapshot.started_at).toFixed(3)}s`;
      const finish = record.finished_at === null ? "" : ` · finished +${(record.finished_at - snapshot.started_at).toFixed(3)}s`;
      const timing = node("span", `Accepted +${(record.accepted_at - snapshot.started_at).toFixed(3)}s${start}${finish} · ${Math.round(wait)} ms wait · ${elapsed}`, "receipt-meta");
      const outcomes = node("span", record.results.map((result) => `${result.device_id}: ${result.status === "completed" ? result.state?.on ? "ON" : "OFF" : result.status}${result.error ? ` (${result.error})` : ""}`).join(" · "), `receipt-outcomes ${record.status === "failed" ? "outcome failed" : ""}`);
      row.append(title, timing, outcomes, node("span", record.id, "receipt-id"));
      if (record.superseded_by) row.append(node("span", `Not executed; superseded by ${record.superseded_by}. Inspect that receipt for the final outcome.`, "receipt-meta"));
      rows.push(row);
    }
    $("history").replaceChildren(...(rows.length ? rows : [node("li", "Send a command in either window to see it here.", "empty")]));
    const pair = snapshot.commands.filter((record) => conflictIds.includes(record.id)).sort((a, b) => a.sequence - b.sequence);
    if (pair.length === 2) {
      const order = pair.map((record) => `${record.action.toUpperCase()} #${record.sequence} (${record.status})`).join(" → ");
      const expected = pair[1].action === "on" ? "ON" : "OFF";
      const intervening = snapshot.commands.some((record) => record.sequence > pair[0].sequence && record.sequence < pair[1].sequence && record.device_ids.some((id) => pair[0].device_ids.includes(id)));
      const failed = pair.some((record) => ["failed", "cancelled"].includes(record.status));
      $("conflict-result").textContent = `Accepted ${order}. ${failed ? "A command failed or was cancelled; inspect each device outcome." : intervening ? "Another command intervened; inspect the full acceptance order." : `Expected state after this pair: ${expected}.`}`;
    }
  }

  async function refresh() {
    if (polling) return;
    polling = true;
    try { await api("GET", "/api/demo/state"); }
    catch (error) {
      connected = false;
      if (latest) render(latest);
      else $("connection").textContent = "Start the isolated simulator: uv run uvicorn evaluation.demo:app --host 127.0.0.1 --port 8001, then open this page on port 8001.";
    } finally { polling = false; }
  }
  $("assistant-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const text = $("message").value.trim();
    if (!connected || sending || !text) return;
    sending = true;
    render(latest);
    message("Sent. Accepted device work will appear in shared history…");
    try { message((await api("POST", "/api/assistant/v1/message", { message: text })).text); }
    catch (error) { message(`${error.message} Inspect shared history before repeating a device command.`); }
    finally { sending = false; render(latest); refresh(); }
  });
  $("send-conflict").addEventListener("click", async () => {
    if ($("send-conflict").disabled) return;
    submittingConflict = true;
    conflictIds = [];
    $("conflict-result").dataset.commandIds = "";
    $("conflict-result").textContent = "Submitting both competing room requests…";
    render(latest);
    const outcomes = await BeanRoomConflict.submit(api, $("conflict-room").value, $("conflict-action").value);
    conflictIds = outcomes.filter((outcome) => outcome.status === "fulfilled").map((outcome) => outcome.value.id);
    $("conflict-result").dataset.commandIds = JSON.stringify(conflictIds);
    $("conflict-result").textContent = conflictIds.length === 2 ? "Both requests accepted. Reading their server order…" : "A request failed or its receipt was lost. Inspect shared history before repeating it; accepted work may still execute.";
    submittingConflict = false;
    render(latest);
    refresh();
  });
  for (const button of document.querySelectorAll("[data-message]")) button.addEventListener("click", () => { $("message").value = button.dataset.message; $("message").focus(); });
  $("reset").addEventListener("click", async () => {
    if ($("reset").disabled) return;
    resetting = true;
    render(latest);
    try { await api("POST", "/api/demo/reset"); message("Devices reset: OFF, online, 200 ms delay. Command history preserved."); }
    catch (error) { message(error.message); }
    finally { resetting = false; render(latest); }
  });
  setInterval(() => { if (!document.hidden) refresh(); }, 1000);
  refresh();
})();
