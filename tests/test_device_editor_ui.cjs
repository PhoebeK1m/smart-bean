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
      return { ok: true, json: async () => options ? { ...config, ...JSON.parse(options.body), online: true } : config };
    },
    renderDeviceViews() {}, refreshDevices() {},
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

test("editing existing mock exposes only name/room and Add resets to Tuya", async () => {
  const { context, get, requests } = setup({ id: "desk", type: "mock", name: "Desk" });
  await context.showEditForm("desk");
  assert.equal(get(".tuya-fields").hidden, true);
  await context.onAddDeviceSubmit({ preventDefault() {} });
  assert.deepEqual(JSON.parse(requests[1].options.body), { name: "Desk", room: null });
  context.showAddForm();
  assert.equal(get(".tuya-fields").hidden, false);
  get("field-name").value = "New Plug";
  get("field-dev-id").value = "new-id";
  get("field-address").value = "192.168.0.205";
  get("field-key-env").value = "BEAN_TUYA_KEY_NEW";
  await context.onAddDeviceSubmit({ preventDefault() {} });
  assert.equal(requests[2].options.method, "POST");
  assert.equal(JSON.parse(requests[2].options.body).type, "tuya");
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
