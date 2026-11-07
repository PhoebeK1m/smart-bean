const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const { test } = require("node:test");

function setup() {
  const elements = new Map(), events = {}, sockets = [], nodes = [];
  const timers = new Map();
  let timerID = 0;
  let stopped = 0, permissionCalls = 0, woken = 0, idle = true;
  function get(id) {
    if (!elements.has(id)) elements.set(id, { checked: false, disabled: false, hidden: true, textContent: "", events: {}, attributes: {}, setAttribute(name, value) { this.attributes[name] = value; }, addEventListener(name, fn) { this.events[name] = fn; } });
    return elements.get(id);
  }
  const context = vm.createContext({
    document: { hidden: false, getElementById: get, addEventListener(name, fn) { events[name] = fn; } },
    addEventListener(name, fn) { events[name] = fn; },
    navigator: { mediaDevices: { getUserMedia: async () => {
      permissionCalls++;
      return { getTracks: () => [{ stop() { stopped++; } }] };
    } } },
    location: { protocol: "http:", host: "localhost:8000" }, isSecureContext: true,
    setTimeout: (fn, delay) => { timers.set(++timerID, { fn, delay }); return timerID; },
    clearTimeout: id => timers.delete(id), setInterval: () => 1, clearInterval() {},
    AudioContext: class {
      sampleRate = 16000;
      audioWorklet = { addModule: async () => {} };
      createMediaStreamSource() { return { connect() {}, disconnect() {} }; }
      async close() {}
      async resume() {}
    },
    AudioWorkletNode: class {
      port = {};
      constructor() { nodes.push(this); }
      connect() {}
      disconnect() {}
    },
    WebSocket: class {
      static OPEN = 1;
      readyState = 1;
      bufferedAmount = 0;
      sent = [];
      constructor(url) { this.url = url; sockets.push(this); }
      send(data) { this.sent.push(data); }
      close() { this.closed = true; this.onclose?.(); }
    },
  });
  vm.runInContext(fs.readFileSync("app/static/js/wake.js", "utf8"), context);
  const wake = new context.BeanWake({ canListen: () => idle, onWake() { woken++; idle = false; } });
  wake.init({ enabled: true, wake: true, stt: true });
  return { context, wake, get, events, sockets, nodes, timers, stopped: () => stopped, permissionCalls: () => permissionCalls, woken: () => woken, busy: () => { idle = false; }, ready: () => { idle = true; } };
}

test("wake is off by default and never requests the microphone on init", () => {
  const s = setup();
  assert.equal(s.permissionCalls(), 0);
  assert.equal(s.wake.checkbox.checked, false);
  s.wake.init({ enabled: true, wake: false, stt: true });
  assert.equal(s.wake.checkbox.disabled, true);
});

test("wake detection hands off once, releases capture, and cannot self-trigger while busy", async () => {
  const s = setup();
  s.wake.checkbox.checked = true;
  await s.wake.start();
  const socket = s.sockets[0];
  socket.onmessage({ data: '{"event":"ready"}' });
  s.nodes[0].port.onmessage({ data: new Float32Array(512) });
  assert.equal(socket.sent.length, 1);
  socket.onmessage({ data: '{"event":"wake"}' });
  socket.onmessage({ data: '{"event":"wake"}' });
  assert.equal(s.woken(), 1);
  assert.equal(s.stopped(), 1);
  assert.equal(socket.closed, true);
  s.wake.tick();
  assert.equal(s.permissionCalls(), 1);
});

test("speech processing stops audio forwarding before the next polling tick", async () => {
  const s = setup();
  s.wake.checkbox.checked = true;
  await s.wake.start();
  s.sockets[0].onmessage({ data: '{"event":"ready"}' });
  s.busy();
  s.nodes[0].port.onmessage({ data: new Float32Array(512) });
  assert.equal(s.sockets[0].sent.length, 0);
  s.wake.tick();
  assert.equal(s.stopped(), 1);
});

test("hiding the page releases the microphone but preserves opt-in for return", async () => {
  const s = setup();
  s.wake.checkbox.checked = true;
  await s.wake.start();
  s.context.document.hidden = true;
  s.events.visibilitychange();
  assert.equal(s.wake.checkbox.checked, true);
  assert.equal(s.stopped(), 1);
  assert.equal(s.sockets[0].closed, true);
  s.context.document.hidden = false;
  s.wake.nextStart = 0;
  s.events.visibilitychange();
  await new Promise(setImmediate);
  assert.equal(s.permissionCalls(), 2);
  s.wake.disable();
});

test("late microphone permission after disabling wake is released", async () => {
  const s = setup();
  let resolve, stopped = false;
  s.context.navigator.mediaDevices.getUserMedia = () => new Promise(done => { resolve = done; });
  const pending = s.wake.start();
  s.wake.disable();
  resolve({ getTracks: () => [{ stop() { stopped = true; } }] });
  await pending;
  assert.equal(stopped, true);
  assert.equal(s.sockets.length, 0);
});

test("disconnect or network backpressure disables wake, without retries", async () => {
  const s = setup();
  s.wake.checkbox.checked = true;
  await s.wake.start();
  s.sockets[0].onmessage({ data: '{"event":"ready"}' });
  s.sockets[0].bufferedAmount = 32001;
  s.nodes[0].port.onmessage({ data: new Float32Array(512) });
  s.wake.tick();
  assert.equal(s.wake.checkbox.checked, false);
  assert.equal(s.permissionCalls(), 1);
  assert.equal(s.stopped(), 1);
});

test("footer toggle stays visible and can enable and disable listening", async () => {
  const s = setup();
  const indicator = s.get("assistant-wake-indicator");
  assert.equal(indicator.hidden, false);
  assert.equal(indicator.textContent, "MIC OFF · TURN ON");
  assert.equal(indicator.attributes["aria-pressed"], "false");
  indicator.events.click();
  await new Promise(setImmediate);
  assert.equal(s.wake.checkbox.checked, true);
  s.sockets[0].onmessage({ data: '{"event":"ready"}' });
  assert.equal(indicator.textContent, "MIC ON · WAKE OFF");
  assert.equal(indicator.attributes["aria-pressed"], "true");
  indicator.events.click();
  assert.equal(s.wake.checkbox.checked, false);
  assert.equal(indicator.hidden, false);
  assert.equal(indicator.textContent, "MIC OFF · TURN ON");
  assert.equal(indicator.attributes["aria-pressed"], "false");
  assert.equal(s.stopped(), 1);
  assert.equal(s.sockets[0].closed, true);
});

test("unavailable wake keeps a visible disabled footer toggle", () => {
  const s = setup();
  s.wake.init({ enabled: false });
  const indicator = s.get("assistant-wake-indicator");
  assert.equal(indicator.hidden, false);
  assert.equal(indicator.disabled, true);
  assert.equal(indicator.textContent, "MIC UNAVAILABLE");
  s.wake.enable();
  assert.equal(s.permissionCalls(), 0);
});

test("wake re-arms after consecutive commands until explicitly switched off", async () => {
  const s = setup();
  s.wake.enable();
  await new Promise(setImmediate);
  for (let command = 0; command < 2; command++) {
    const socket = s.sockets[command];
    socket.onmessage({ data: '{"event":"ready"}' });
    socket.onmessage({ data: '{"event":"wake"}' });
    assert.equal(s.woken(), command + 1);
    assert.equal(s.wake.checkbox.checked, true);
    s.wake.resume();
    assert.equal(s.permissionCalls(), command + 1);
    s.ready();
    s.wake.nextStart = 0;
    s.wake.resume();
    await new Promise(setImmediate);
    assert.equal(s.permissionCalls(), command + 2);
  }
  s.wake.disable();
  s.wake.nextStart = 0;
  s.wake.resume();
  assert.equal(s.permissionCalls(), 3);
});

test("wake arriving during another request preserves opt-in through worker close", async () => {
  const s = setup();
  s.wake.enable();
  await new Promise(setImmediate);
  const socket = s.sockets[0];
  socket.onmessage({ data: '{"event":"ready"}' });
  s.busy();
  socket.onmessage({ data: '{"event":"wake"}' });
  socket.onclose();
  assert.equal(s.woken(), 0);
  assert.equal(s.wake.checkbox.checked, true);
  assert.equal(socket.closed, true);
  s.ready();
  s.wake.nextStart = 0;
  s.wake.resume();
  await new Promise(setImmediate);
  assert.equal(s.permissionCalls(), 2);
  s.wake.disable();
});

test("25-minute renewal preserves opt-in and releases the old worker connection", async () => {
  const s = setup();
  s.wake.checkbox.checked = true;
  await s.wake.start();
  s.sockets[0].onmessage({ data: '{"event":"ready"}' });
  const renewal = [...s.timers.values()].find(timer => timer.delay === 25 * 60 * 1000);
  assert.ok(renewal);
  renewal.fn();
  assert.equal(s.wake.checkbox.checked, true);
  assert.equal(s.sockets[0].closed, true);
  assert.equal(s.stopped(), 1);
  s.wake.nextStart = 0;
  s.wake.tick();
  await new Promise(setImmediate);
  assert.equal(s.permissionCalls(), 2);
  assert.equal(s.sockets.length, 2);
  s.wake.disable();
});

test("a queued renewal cannot restart listening after the user switches it off", async () => {
  const s = setup();
  s.wake.checkbox.checked = true;
  await s.wake.start();
  s.sockets[0].onmessage({ data: '{"event":"ready"}' });
  const renewal = [...s.timers.values()].find(timer => timer.delay === 25 * 60 * 1000);
  s.wake.disable();
  renewal.fn();
  s.wake.nextStart = 0;
  s.wake.tick();
  assert.equal(s.permissionCalls(), 1);
  assert.equal(s.wake.checkbox.checked, false);
});

test("playback rearming skips cooldown but cannot override opt-out or a busy command", async () => {
  const s = setup();
  s.wake.resume({ immediate: true });
  assert.equal(s.permissionCalls(), 0);
  s.wake.checkbox.checked = true;
  s.wake.nextStart = Date.now() + 1500;
  s.busy();
  s.wake.resume({ immediate: true });
  assert.equal(s.permissionCalls(), 0);
  s.ready();
  s.wake.resume({ immediate: true });
  await new Promise(setImmediate);
  assert.equal(s.permissionCalls(), 1);
  s.sockets[0].onmessage({ data: '{"event":"ready"}' });
  s.wake.resume({ immediate: true });
  assert.equal(s.permissionCalls(), 1, "an active listener must not be replaced");
  s.wake.disable();
  s.wake.resume({ immediate: true });
  assert.equal(s.permissionCalls(), 1);
});
