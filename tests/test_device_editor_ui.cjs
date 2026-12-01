const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { test } = require("node:test");

const source = fs.readFileSync(path.join(__dirname, "../app/static/js/app.js"), "utf8");
const editor = source.slice(
  source.indexOf("// ---------- manage devices (add / edit / remove)"),
  source.indexOf("// ---------- settings launcher"),
);

function setup(config) {
  const elements = new Map();
  function element() {
    return {
      value: "", hidden: false, disabled: false, textContent: "", children: [],
      classList: { toggle() {} },
      appendChild(child) { this.children.push(child); },
      addEventListener() {}, setAttribute() {}, scrollIntoView() {}, focus() {},
    };
  }
  function get(id) {
    if (!elements.has(id)) elements.set(id, element());
    return elements.get(id);
  }
  get("add-device-form").reset = () => {
    for (const [id, item] of elements) if (id.startsWith("field-")) item.value = "";
    get("field-version").value = "3.3";
    get("field-switch-dps").value = "1";
  };
  const requests = [];
  const context = vm.createContext({
    document: { getElementById: get, querySelector: get, createElement: element },
    state: { devices: new Map([[config.id, config]]) },
    fetch: async (url, options) => {
      requests.push({ url, options });
      if (url === "/api/device-setup/discovered") return { ok: true, json: async () => ({ available: true, devices: [], discovered_at: null }) };
      return { ok: true, json: async () => options ? { ...config, ...JSON.parse(options.body), online: true } : config };
    },
    renderDeviceViews() {}, refreshDevices() {},
    acceptDeviceState(device) { context.state.devices.set(device.id, device); },
    setTimeout, clearTimeout, REMOVE_CONFIRM_MS: 2000,
  });
  vm.runInContext(editor, context);
  return { context, get, requests };
}

const plug = {
  id: "plug", name: "Plug", type: "tuya", room: "Office",
  dev_id: "paired-id", address: "192.168.0.204",
  local_key_env: "BEAN_TUYA_KEY_TEST", version: 3.5, switch_dps: 20,
};

test("edit prefills saved configuration and PATCHes the same ID", async () => {
  const { context, get, requests } = setup(plug);
  await context.showEditForm("plug");
  assert.equal(get("field-address").value, plug.address);
  assert.equal(get("field-key-env").value, plug.local_key_env);
  assert.equal(get("device-form-title").textContent, "Edit Device");
  get("field-name").value = "Reading Lamp";
  await context.onAddDeviceSubmit({ preventDefault() {} });
  assert.equal(requests[1].url, "/api/devices/plug");
  assert.equal(requests[1].options.method, "PATCH");
  const payload = JSON.parse(requests[1].options.body);
  assert.equal(payload.name, "Reading Lamp");
  assert.equal(payload.version, 3.5);
  assert.equal(payload.switch_dps, 20);
  assert.equal(payload.type, undefined);
  assert.equal(get("add-device-form").hidden, true);
  assert.equal(get("form-save").disabled, false);
});

test("editing existing mock exposes classification and Add resets to Tuya", async () => {
  const { context, get, requests } = setup({ id: "desk", type: "mock", name: "Desk" });
  await context.showEditForm("desk");
  assert.equal(get(".tuya-fields").hidden, true);
  await context.onAddDeviceSubmit({ preventDefault() {} });
  assert.deepEqual(JSON.parse(requests[1].options.body), { name: "Desk", room: null, category: null, subtype: null });
  await context.showAddForm();
  assert.equal(get(".tuya-fields").hidden, false);
  get("field-name").value = "New Plug";
  get("field-dev-id").value = "new-id";
  get("field-address").value = "192.168.0.205";
  get("field-key-env").value = "BEAN_TUYA_KEY_NEW";
  await context.onAddDeviceSubmit({ preventDefault() {} });
  assert.equal(requests.at(-1).options.method, "POST");
  assert.equal(JSON.parse(requests.at(-1).options.body).type, "tuya");
});

test("failed save keeps form and restores controls", async () => {
  const { context, get } = setup(plug);
  await context.showEditForm("plug");
  context.fetch = async () => ({ ok: false, json: async () => ({ detail: "Cannot save" }) });
  await context.onAddDeviceSubmit({ preventDefault() {} });
  assert.equal(get("form-message").textContent, "CANNOT SAVE");
  assert.equal(get("add-device-form").hidden, false);
  assert.equal(get("form-save").disabled, false);
});

test("category and light type round-trip without guessing from the name", async () => {
  const { context, get, requests } = setup({ ...plug, category: "light", subtype: "ceiling" });
  await context.showEditForm("plug");
  assert.equal(get("field-category").value, "light");
  assert.equal(get("field-subtype").value, "ceiling");
  get("field-category").value = "fan";
  await context.onAddDeviceSubmit({ preventDefault() {} });
  assert.equal(requests.length, 1);
  get("field-subtype").value = "";
  await context.onAddDeviceSubmit({ preventDefault() {} });
  const payload = JSON.parse(requests[1].options.body);
  assert.equal(payload.category, "fan");
  assert.equal(payload.subtype, null);
});

test("cancel prevents late config responses reopening the editor", async () => {
  const { context, get } = setup(plug);
  let resolve;
  context.fetch = () => new Promise((done) => { resolve = done; });
  const pending = context.showEditForm("plug");
  context.hideAddForm();
  resolve({ ok: true, json: async () => plug });
  await pending;
  assert.equal(get("add-device-form").hidden, true);
});

test("Add Device markup offers no mock selector", () => {
  const html = fs.readFileSync(path.join(__dirname, "../app/static/index.html"), "utf8");
  assert.doesNotMatch(html, /data-type="mock"|>MOCK<|class="type-toggle"/);
});

test("discovery fills connection fields and explains a missing injected key", async () => {
  const { context, get } = setup(plug);
  context.fetch = async () => ({ ok: true, json: async () => ({ available: true, devices: [{ ...plug, key_available: false }], discovered_at: "2026-11-30T12:00:00Z" }) });
  await context.showAddForm();
  get("discovered-device").value = "0";
  context.selectDiscoveredDevice();
  assert.equal(get("field-address").value, plug.address);
  assert.equal(get("field-key-env").value, plug.local_key_env);
  assert.equal(get("field-switch-dps").value, 20);
  assert.match(get("discovery-message").textContent, /has not loaded.*key/);
});

test("connection check issues no toggle and does not resurrect removed devices", async () => {
  const { context, requests } = setup(plug);
  let release;
  context.fetch = (url, options) => {
    requests.push({ url, options });
    return new Promise((resolve) => { release = resolve; });
  };
  const pending = context.checkDeviceConnection("plug");
  context.state.devices.delete("plug");
  release({ ok: true, json: async () => ({ ...plug, online: true }) });
  await pending;
  assert.equal(requests[0].url, "/api/devices/plug/check");
  assert.equal(context.state.devices.has("plug"), false);
});

test("duplicate connection checks are suppressed and offline guidance is shown", async () => {
  const { context, get } = setup(plug);
  let calls = 0, release;
  context.fetch = () => { calls += 1; return new Promise((resolve) => { release = resolve; }); };
  const pending = context.checkDeviceConnection("plug");
  await context.checkDeviceConnection("plug");
  assert.equal(calls, 1);
  release({ ok: true, json: async () => ({ ...plug, online: false, error: "Check power and Wi-Fi" }) });
  await pending;
  assert.match(get("manage-message").textContent, /Check power and Wi-Fi/);
});

test("an older discovery response cannot replace newer connection suggestions", async () => {
  const { context, get } = setup(plug);
  const replies = [];
  context.fetch = () => new Promise((resolve) => replies.push(resolve));
  const old = context.showAddForm();
  const recent = context.loadDiscoveredDevices();
  replies[1]({ ok: true, json: async () => ({ available: true, devices: [{ ...plug, address: "192.0.2.20" }] }) });
  await recent;
  replies[0]({ ok: true, json: async () => ({ available: true, devices: [{ ...plug, address: "192.0.2.10" }] }) });
  await old;
  get("discovered-device").value = "0";
  context.selectDiscoveredDevice();
  assert.equal(get("field-address").value, "192.0.2.20");
});

test("browser discovery submits login then loads automatically saved devices", async () => {
  const { context, get, requests } = setup(plug);
  get("discovery-user-code").value = " user-code ";
  get("discovery-age").value = "age1public";
  context.fetch = async (url, options) => {
    requests.push({ url, options });
    const result = url.endsWith("/discovered")
      ? { available: true, devices: [{ ...plug, configured_id: plug.id, key_available: true }] }
      : options?.method === "POST" ? { status: "starting" } : { status: "complete", count: 1 };
    return { ok: true, json: async () => result };
  };
  await context.startDiscovery();
  assert.deepEqual(JSON.parse(requests[0].options.body), { user_code: "user-code", age: "age1public" });
  assert.equal(requests[0].url, "/api/device-setup/discovery");
  assert.equal(get("discovery-user-code").value, "");
  assert.equal(get("discovery-qr").hidden, true);
  assert.equal(get("discovery-start").disabled, false);
  assert.match(get("discovery-progress").textContent, /1 device\(s\) saved/);
  assert.match(get("discovered-device").children.at(-1).textContent, /saved — edit/);
});

test("selecting an automatically saved device edits its preserved settings", async () => {
  const { context, get, requests } = setup(plug);
  context.fetch = async (url, options) => {
    requests.push({ url, options });
    const result = url.endsWith("/discovered")
      ? { available: true, devices: [{ ...plug, name: "Factory name", switch_dps: 1, configured_id: plug.id }] }
      : url.endsWith("/discovery") ? { status: "idle" } : plug;
    return { ok: true, json: async () => result };
  };
  await context.showAddForm();
  get("discovered-device").value = "0";
  await context.selectDiscoveredDevice();
  assert.equal(get("device-form-title").textContent, "Edit Device");
  assert.equal(get("field-name").value, plug.name);
  assert.equal(get("field-room").value, plug.room);
  assert.equal(get("field-switch-dps").value, 20);
  assert.equal(requests.at(-1).url, "/api/devices/plug/config");
});

test("reload imports terminal results and restores controls after failure", async () => {
  const { context, get, requests } = setup(plug);
  context.fetch = async (url, options) => {
    requests.push({ url, options });
    return { ok: false, json: async () => ({ detail: "Could not load encrypted keys" }) };
  };
  await context.reloadDiscoveredDevices();
  assert.equal(requests[0].url, "/api/device-setup/import");
  assert.equal(requests[0].options.method, "POST");
  assert.match(get("discovery-message").textContent, /encrypted keys/);
  assert.equal(get("discovery-reload").disabled, false);
});

test("closing the form prevents a late QR response from reappearing", async () => {
  const { context, get } = setup(plug);
  let release;
  context.fetch = () => new Promise((resolve) => { release = resolve; });
  const pending = context.pollDiscovery();
  context.hideAddForm();
  release({ ok: true, json: async () => ({ status: "waiting", qr: "data:image/svg+xml;base64,QR" }) });
  await pending;
  assert.equal(get("discovery-qr").hidden, true);
  assert.equal(get("discovery-qr").src, "");
});

test("cancel removes the QR code and allows another scan", async () => {
  const { context, get, requests } = setup(plug);
  context.showDiscoveryStatus({ status: "waiting", qr: "data:image/svg+xml;base64,QR" });
  assert.equal(get("discovery-qr").hidden, false);
  context.fetch = async (url, options) => {
    requests.push({ url, options });
    return { ok: true, json: async () => ({ status: "cancelled" }) };
  };
  await context.cancelDiscovery();
  assert.equal(requests[0].options.method, "DELETE");
  assert.equal(get("discovery-qr").hidden, true);
  assert.equal(get("discovery-qr").src, "");
  assert.equal(get("discovery-start").disabled, false);
});
