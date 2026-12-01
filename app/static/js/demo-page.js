(() => {
  "use strict";
  const element = (id) => document.getElementById(id);
  const stageDescriptions = new Map(Array.from(element("stages").children, (row) => [row.dataset.stage, {
    name: row.querySelector("strong").textContent,
    description: row.querySelector("span").textContent,
  }]));
  const stageRows = new Map();
  const commandRows = new Map();
  const observed = new Map();
  let devices = [];
  let running = false;
  let controller;
  let report;

  async function api(method, path, body) {
    const timeout = new AbortController();
    const timer = setTimeout(() => timeout.abort(), 45000);
    try {
      const response = await fetch(path, {
        method, signal: timeout.signal, cache: "no-store",
        headers: body ? { "Content-Type": "application/json" } : {},
        body: body ? JSON.stringify(body) : undefined,
      });
      if (!response.ok) {
        const result = await response.json().catch(() => ({}));
        const error = new Error(typeof result.detail === "string" ? result.detail : `Request failed (${response.status}).`);
        error.status = response.status;
        throw error;
      }
      return await response.json();
    } finally { clearTimeout(timer); }
  }

  function selection() { return [element("first-device").value, element("second-device").value]; }
  function configure() {
    const selected = selection().map((id) => devices.find((device) => device.id === id));
    const physical = selected.some((device) => device?.type === "tuya");
    element("physical-consent").hidden = !physical;
    element("mode").textContent = physical ? "Physical devices · selected targets only" : "Simulated devices";
    element("run").disabled = running || !selected.every(Boolean) || selected[0]?.id === selected[1]?.id || (physical && !element("allow-physical").checked);
    renderStates([]);
  }

  function renderStates(states) {
    for (const state of states) {
      const current = observed.get(state.id);
      if (!current || current.epoch !== state.epoch || current.revision <= state.revision) observed.set(state.id, state);
    }
    element("device-states").replaceChildren();
    for (const id of selection()) {
      const state = observed.get(id);
      if (!state) continue;
      const card = document.createElement("div");
      const name = document.createElement("strong");
      name.textContent = state.name;
      const power = document.createElement("span");
      power.textContent = !state.online ? "OFFLINE" : state.on ? "ON" : "OFF";
      card.className = state.online && state.on ? "on" : "";
      card.append(name, power);
      element("device-states").append(card);
    }
  }

  function update(event) {
    if (event.type === "stage") {
      const { entry } = event;
      const presentation = stageDescriptions.get(entry.name) || entry;
      let row = stageRows.get(entry.name);
      if (!row) {
        row = document.createElement("li");
        stageRows.set(entry.name, row);
        element("stages").append(row);
      }
      row.replaceChildren();
      const title = document.createElement("strong");
      title.className = entry.status;
      const elapsed = Number.isFinite(entry.elapsed_ms) ? ` · ${Math.round(entry.elapsed_ms)} ms` : "";
      title.textContent = `${entry.status === "passed" ? "✓" : entry.status === "running" ? "…" : "!"} ${presentation.name} · ${entry.status}${elapsed}`;
      const detail = document.createElement("span");
      detail.textContent = presentation.description;
      row.append(title, detail);
      element("status").textContent = `${presentation.name} — ${entry.status}`;
      if (entry.status === "passed" && ["Serial baseline", "Independent commands"].includes(entry.name)) {
        element(entry.name === "Serial baseline" ? "serial-time" : "concurrent-time").textContent = `${Math.round(entry.elapsed_ms)} ms`;
      }
    } else if (event.type === "command") {
      const { record } = event;
      let row = commandRows.get(record.id);
      if (!row) {
        row = document.createElement("tr");
        commandRows.set(record.id, row);
        element("commands").append(row);
      }
      row.replaceChildren();
      const errors = record.results.filter((result) => result.error).map((result) => `${result.device_id}: ${result.error}`).join(", ");
      for (const text of [record.sequence, record.action.toUpperCase(), record.device_ids.join(", "), record.status + (errors ? ` (${errors})` : ""), record.id]) {
        const cell = document.createElement("td");
        cell.textContent = text;
        row.append(cell);
      }
      element("command-count").textContent = `(${commandRows.size})`;
    } else if (event.type === "states") renderStates(event.states);
    else if (event.type === "cleanup") {
      element("stop").disabled = true;
      element("status").textContent = "Finishing accepted commands and restoring starting states…";
    } else if (event.type === "finished") {
      report = event.report;
      element("status").textContent = report.status === "passed" ? "All steps passed. Starting states restored." : `${report.status.toUpperCase()}: ${report.error || "Stopped."}${report.restored ? " Starting states restored." : ""}`;
      element("download").disabled = false;
    }
  }

  async function load() {
    try {
      devices = (await api("GET", "/api/devices")).filter((device) => device.capabilities.includes("switch"));
      for (const id of ["first-device", "second-device"]) {
        element(id).replaceChildren();
        for (const device of devices) {
          const option = document.createElement("option");
          option.value = device.id;
          option.textContent = `${device.name}${device.room ? " · " + device.room : ""}${device.online ? "" : " · offline"}`;
          option.disabled = !device.online;
          element(id).append(option);
        }
      }
      const connected = devices.filter((device) => device.online);
      element("first-device").value = connected[0]?.id || "";
      element("second-device").value = connected.find((device) => device.room !== connected[0]?.room)?.id || connected[1]?.id || "";
      element("status").textContent = connected.length >= 2 ? "Ready. Run the sequence when both devices are available." : "Connect at least two devices, then reload this page.";
      renderStates(devices);
      configure();
    } catch (error) { element("status").textContent = "Could not reach Bean. Start the backend, then reload this page."; }
  }

  element("run").addEventListener("click", async () => {
    if (running || element("run").disabled) return;
    running = true;
    document.body.classList.add("presenting");
    element("configure-demo").hidden = false;
    element("configure-demo").disabled = true;
    window.scrollTo(0, 0);
    controller = new AbortController();
    stageRows.clear(); commandRows.clear();
    element("stages").replaceChildren(); element("commands").replaceChildren();
    element("command-count").textContent = "";
    element("serial-time").textContent = "—"; element("concurrent-time").textContent = "—";
    for (const id of ["run", "first-device", "second-device", "burst", "allow-physical", "download"]) element(id).disabled = true;
    element("stop").disabled = false;
    element("status").textContent = "Checking both connections and saving starting states…";
    try {
      report = await BeanDemoMacro.runMacro({ api, deviceIds: selection(), burst: element("burst").checked, signal: controller.signal, onUpdate: update });
    } catch (error) { element("status").textContent = error.message; }
    finally {
      running = false;
      element("configure-demo").disabled = false;
      element("stop").disabled = true;
      for (const id of ["first-device", "second-device", "burst", "allow-physical"]) element(id).disabled = false;
      configure();
    }
  });
  element("stop").addEventListener("click", () => {
    controller?.abort();
    element("stop").disabled = true;
    element("status").textContent = "Stop requested. Waiting for cleanup…";
  });
  element("configure-demo").addEventListener("click", () => {
    if (running) return;
    document.body.classList.remove("presenting");
    element("configure-demo").hidden = true;
    window.scrollTo(0, 0);
  });
  for (const id of ["first-device", "second-device"]) element(id).addEventListener("change", () => { element("allow-physical").checked = false; configure(); });
  element("allow-physical").addEventListener("change", configure);
  element("download").addEventListener("click", () => {
    if (!report) return;
    const url = URL.createObjectURL(new Blob([JSON.stringify(report, null, 2)], { type: "application/json" }));
    const link = document.createElement("a");
    link.href = url; link.download = "bean-demo-results.json"; link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  let polling = false;
  let lastPoll = performance.now();
  setInterval(async () => {
    if (polling || document.hidden || (!running && performance.now() - lastPoll < 5000)) return;
    polling = true;
    try { renderStates(await api("GET", "/api/devices")); } catch (error) { /* Keep the latest known state. */ }
    finally { polling = false; lastPoll = performance.now(); }
  }, 1000);
  load();
})();
