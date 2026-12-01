const assert = require("node:assert/strict");
const { test } = require("node:test");
const { submit } = require("../app/static/js/room-conflict.js");

test("both conflicting room requests start before either receipt arrives", async () => {
  const calls = [];
  const pending = submit((method, path, body) => new Promise((resolve) => calls.push({ method, path, body, resolve })), "Bedroom", "toggle");
  await Promise.resolve();
  assert.deepEqual(calls.map(({ body }) => body), [{ room: "Bedroom", action: "on" }, { room: "Bedroom", action: "toggle" }]);
  // The server can accept TOGGLE first even though ON was launched first.
  calls[1].resolve({ id: "toggle", sequence: 1 });
  calls[0].resolve({ id: "on", sequence: 2 });
  const outcomes = await pending;
  assert.deepEqual(outcomes.map(({ value }) => value.sequence), [2, 1]);
});

test("one rejected request retains the other receipt and is never retried", async () => {
  const calls = [];
  const outcomes = await submit(async (method, path, body) => {
    calls.push(body);
    if (body.action === "off") throw new Error("Receipt lost");
    return { id: "accepted", sequence: 1 };
  }, "Bedroom", "off");
  assert.equal(calls.length, 2);
  assert.equal(outcomes[0].value.id, "accepted");
  assert.equal(outcomes[1].status, "rejected");
});
