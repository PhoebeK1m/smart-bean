const assert = require("node:assert/strict");
const { test } = require("node:test");
const { runMacro } = require("../app/static/js/demo-macro.js");

// Deliberately small HTTP fixture, with its own boolean state and receipt store.
function fixture({ first = true, second = false, offline = false, failOn = false, lostReceipt = false, reject = false } = {}) {
  const physical = new Map([["a", first], ["b", second]]);
  const receipts = new Map();
  const calls = [];
  let sequence = 0, time = 0, faultInjected = false;
  const states = () => [...physical].map(([id, on]) => ({ id, name: id, type: "mock", online: !(offline && id === "b"), on, capabilities: ["switch"] }));
  const copy = (record) => JSON.parse(JSON.stringify(record));
  async function api(method, path, body) {
    calls.push({ method, path, body });
    time += 5;
    if (path.endsWith("/check")) return states().find((state) => path.includes(`/${state.id}/`));
    if (path === "/api/devices") return states();
    if (method === "POST") {
      if (reject && body.action === "on" && !faultInjected) {
        faultInjected = true;
        throw Object.assign(new Error("Queue full"), { status: 429 });
      }
      const record = { id: `receipt-${++sequence}`, sequence, action: body.action, device_ids: body.device_ids, status: "queued", results: [] };
      receipts.set(record.id, record);
      if (lostReceipt && body.action === "on" && !faultInjected) {
        faultInjected = true;
        throw new Error("Disconnected before receipt");
      }
      return copy(record);
    }
    const record = receipts.get(path.split("/").at(-1));
    assert.ok(record, path);
    if (method === "DELETE") record.status = "cancelled";
    else if (record.status === "queued") {
      if (failOn && record.action === "on" && !faultInjected) {
        faultInjected = true;
        record.status = "failed";
      } else {
        for (const id of record.device_ids) physical.set(id, record.action === "toggle" ? !physical.get(id) : record.action === "on");
        record.status = "completed";
      }
    }
    return copy(record);
  }
  return { api, physical, calls, receipts, now: () => time, pause: async () => { time += 60; } };
}

test("macro verifies all five scenarios and restores the exact starting mixture", async () => {
  const fake = fixture();
  const stages = [];
  const report = await runMacro({ ...fake, deviceIds: ["a", "b"], burst: true, onUpdate: (event) => {
    if (event.type === "stage" && event.entry.status === "passed") stages.push(event.entry.name);
  } });
  assert.equal(report.status, "passed");
  assert.equal(report.restored, true);
  assert.equal(stages.length, 5);
  assert.deepEqual([...fake.physical], [["a", true], ["b", false]]);
  assert.equal(new Set(report.commands.map((record) => record.id)).size, report.commands.length);
  assert.ok(report.commands.every((record) => record.status === "completed"));
  const toggles = report.commands.filter((record) => record.action === "toggle");
  assert.equal(toggles.length, 12);
  assert.equal(toggles.filter((record) => record.device_ids.length === 2).length, 2);
});

test("independent scene accepts both commands before observing completion", async () => {
  const fake = fixture();
  let sceneStart;
  await runMacro({ ...fake, deviceIds: ["a", "b"], onUpdate: (event) => {
    if (event.type === "stage" && event.entry.name === "Independent commands" && event.entry.status === "running") sceneStart = fake.calls.length;
  } });
  const calls = fake.calls.slice(sceneStart);
  const firstOn = calls.findIndex((call) => call.method === "POST" && call.body?.action === "on");
  assert.deepEqual(calls.slice(firstOn, firstOn + 2).map((call) => [call.method, call.body.device_ids]), [["POST", ["a"]], ["POST", ["b"]]]);
});

test("offline preflight sends no power commands", async () => {
  const fake = fixture({ offline: true });
  const report = await runMacro({ ...fake, deviceIds: ["a", "b"] });
  assert.equal(report.status, "failed");
  assert.equal(fake.receipts.size, 0);
  assert.deepEqual([...fake.physical], [["a", true], ["b", false]]);
});

test("stop cancels accepted work and restores before finishing", async () => {
  const fake = fixture({ first: false });
  const controller = new AbortController();
  const report = await runMacro({ ...fake, deviceIds: ["a", "b"], signal: controller.signal, onUpdate: (event) => {
    if (event.type === "command" && event.record.action === "on") controller.abort();
  } });
  assert.equal(report.status, "stopped");
  assert.equal(report.restored, true);
  assert.ok(fake.calls.some((call) => call.method === "DELETE"));
  assert.deepEqual([...fake.physical.values()], [false, false]);
  assert.equal(report.stages.length, 1);
});

test("failed execution is reported without retrying the failed ON", async () => {
  const fake = fixture({ first: false, failOn: true });
  const report = await runMacro({ ...fake, deviceIds: ["a", "b"] });
  assert.equal(report.status, "failed");
  assert.equal(report.restored, true);
  assert.equal([...fake.receipts.values()].filter((record) => record.action === "on").length, 1);
});

test("lost acceptance receipt stops the macro and prevents unsafe restoration", async () => {
  const fake = fixture({ lostReceipt: true });
  const report = await runMacro({ ...fake, deviceIds: ["a", "b"] });
  assert.equal(report.status, "failed");
  assert.equal(report.restored, false);
  assert.match(report.error, /outcome is unknown/);
  assert.equal(fake.receipts.size, 2); // Initial OFF plus the command with a lost receipt.
});

test("definite queue rejection restores known state and does not retry", async () => {
  const fake = fixture({ reject: true });
  const report = await runMacro({ ...fake, deviceIds: ["a", "b"] });
  assert.equal(report.status, "failed");
  assert.equal(report.restored, true);
  assert.equal(report.stages.length, 1);
  assert.deepEqual([...fake.physical], [["a", true], ["b", false]]);
});

test("duplicate targets are rejected before any device access", async () => {
  const fake = fixture();
  await assert.rejects(runMacro({ ...fake, deviceIds: ["a", "a"] }), /different devices/);
  assert.equal(fake.calls.length, 0);
});
