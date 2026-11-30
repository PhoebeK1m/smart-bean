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
