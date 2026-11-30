const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { test } = require("node:test");

test("an older HTTP poll must not replace the completed command response", async () => {
  const root = process.env.BEAN_SOURCE_ROOT || process.cwd();
  const source = fs.readFileSync(path.join(root, "app/static/js/app.js"), "utf8");
  const code = source.slice(source.indexOf("  async function onDeviceTap(id)"), source.indexOf("  // ---------- room detail"));
  const initial = { id: "lamp", name: "Lamp", online: true, on: false };
  let deliverPoll;
  const delayedPoll = new Promise((resolve) => { deliverPoll = resolve; });
  const state = { devices: new Map([["lamp", initial]]), pending: new Set() };
  const context = vm.createContext({
    state,
    renderDeviceViews() {},
    fetch: (url) => url === "/api/devices"
      ? delayedPoll
      : Promise.resolve({ ok: true, json: async () => ({ ...initial, on: true }) }),
  });
  vm.runInContext(code, context);
  const polling = context.refreshDevices();
  await context.onDeviceTap("lamp");
  assert.equal(state.devices.get("lamp").on, true);
  assert.equal(state.pending.has("lamp"), false);
  deliverPoll({ ok: true, json: async () => [initial] });
  await polling;
  assert.equal(state.devices.get("lamp").on, true);
});

test("server revisions reject an older observation and an older deletion snapshot", async () => {
  const source = fs.readFileSync(path.join(process.cwd(), "app/static/js/app.js"), "utf8");
  const code = source.slice(source.indexOf("  async function onDeviceTap(id)"), source.indexOf("  // ---------- room detail"));
  const current = { id: "lamp", online: true, on: true, epoch: "server", revision: 3 };
  const state = { devices: new Map([["lamp", current]]), pending: new Set() };
  let payload = [{ ...current, on: false, revision: 2 }];
  const context = vm.createContext({
    state, renderDeviceViews() {},
    fetch: async () => ({ ok: true, headers: { get: name => name === "X-Bean-Epoch" ? "server" : "2" }, json: async () => payload }),
  });
  vm.runInContext(code, context);
  await context.refreshDevices();
  assert.equal(state.devices.get("lamp").on, true);
  payload = [];
  await context.refreshDevices();
  assert.equal(state.devices.get("lamp").on, true);
});

test("overlapping HTTP polls cannot publish in reverse request order", async () => {
  const source = fs.readFileSync(path.join(process.cwd(), "app/static/js/app.js"), "utf8");
  const code = source.slice(source.indexOf("  async function onDeviceTap(id)"), source.indexOf("  // ---------- room detail"));
  const responses = [];
  const state = { devices: new Map(), pending: new Set() };
  const context = vm.createContext({ state, renderDeviceViews() {}, fetch: () => new Promise(resolve => responses.push(resolve)) });
  vm.runInContext(code, context);
  const older = context.refreshDevices();
  const newer = context.refreshDevices();
  responses[1]({ ok: true, json: async () => [{ id: "lamp", online: true, on: true }] });
  await newer;
  responses[0]({ ok: true, json: async () => [{ id: "lamp", online: true, on: false }] });
  await older;
  assert.equal(state.devices.get("lamp").on, true);
});
