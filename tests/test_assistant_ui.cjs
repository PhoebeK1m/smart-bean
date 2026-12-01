const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { test } = require("node:test");

const source = fs.readFileSync(path.join(__dirname, "../app/static/js/app.js"), "utf8");
const code = source.slice(source.indexOf("// ---------- optional text assistant"), source.indexOf("// ---------- boot"));

test("request is above a separately labeled response section", () => {
  const html = fs.readFileSync(path.join(__dirname, "../app/static/index.html"), "utf8");
  const input = html.match(/<section class="assistant-input-section"[\s\S]*?<\/section>/)[0];
  const output = html.match(/<section class="assistant-output-section"[\s\S]*?<\/section>/)[0];
  assert.ok(html.indexOf(input) < html.indexOf(output));
  assert.match(input, /YOU \/ REQUEST/);
  assert.match(input, /id="assistant-form"/);
  assert.match(input, /id="assistant-record"/);
  assert.doesNotMatch(input, /id="assistant-response"/);
  assert.match(output, /BEAN \/ RESPONSE/);
  assert.match(output, /id="assistant-response"/);
  assert.match(output, /id="assistant-choices"/);
});

function setup(enabled = true) {
  const elements = new Map();
  function element() {
    return {
      hidden: false, disabled: false, value: "", textContent: "", children: [],
      listeners: {}, attributes: {}, classes: new Set(),
      get classList() { return { add: (name) => this.classes.add(name) }; },
      replaceChildren() { this.children = []; },
      appendChild(child) { this.children.push(child); },
      contains(target) { return this === target || this.children.some(child => child.contains(target)); },
      addEventListener(name, callback) { this.listeners[name] = callback; },
      setAttribute(name, value) { this.attributes[name] = value; },
      focus() {},
      set innerHTML(_) { throw new Error("Assistant content must not be interpreted as HTML"); },
    };
  }
  function get(id) {
    if (!elements.has(id)) elements.set(id, element());
    return elements.get(id);
  }
  get("assistant-panel").hidden = true;
  const requests = [];
  let refreshes = 0;
  const context = vm.createContext({
    document: {
      getElementById: get, createElement: element, querySelectorAll: () => [], querySelector: () => null,
      listeners: {},
      addEventListener(name, callback) { this.listeners[name] = callback; },
    },
    fetch: async (url, options) => {
      requests.push({ url, options });
      return { ok: true, json: async () => url.endsWith("/status") ? { enabled } : { status: "ok", text: "Done", choices: [] } };
    },
    AbortController, setTimeout, clearTimeout,
    refreshDevices() { refreshes += 1; },
  });
  vm.runInContext(code, context);
  return { context, get, requests, refreshes: () => refreshes };
}

test("disabled assistant leaves mascot passive and panel hidden", async () => {
  const { context, get } = setup(false);
  await context.initAssistant();
  assert.equal(get("bean-mascot").listeners.click, undefined);
  assert.equal(get("assistant-panel").hidden, true);
});

test("mascot opens panel with keyboard support, settings binding remains", async () => {
  const { context, get } = setup();
  await context.initAssistant();
  get("bean-mascot").listeners.keydown({ key: "Enter", preventDefault() {} });
  assert.equal(get("assistant-panel").hidden, false);
  assert.equal(get("bean-mascot").attributes["aria-expanded"], "true");
  assert.match(source, /getElementById\("settings-trigger"\)\.addEventListener\("click", openSettings\)/);
});

test("outside taps dismiss the assistant while panel and mascot taps remain usable", async () => {
  const { context, get } = setup();
  await context.initAssistant();
  const panel = get("assistant-panel");
  const mascot = get("bean-mascot");
  panel.appendChild(get("assistant-form"));
  get("assistant-form").appendChild(get("assistant-input"));
  context.document.listeners.click({ target: mascot });
  mascot.listeners.click();
  assert.equal(panel.hidden, false);
  for (const target of [panel, get("assistant-input"), mascot]) {
    context.document.listeners.click({ target });
    assert.equal(panel.hidden, false);
  }
  get("assistant-input").value = "Unsent message";
  context.document.listeners.click({ target: get("page-home") });
  assert.equal(panel.hidden, true);
  assert.equal(mascot.attributes["aria-expanded"], "false");
  assert.equal(get("assistant-input").value, "");
});

test("response is text, ambiguity buttons resend the selected command", async () => {
  const { context, get, requests } = setup();
  await context.initAssistant();
  const calls = [];
  context.fetch = async (url, options) => {
    calls.push(JSON.parse(options.body).message);
    return { ok: true, json: async () => ({ status: "clarification", text: "<script>bad()</script>", choices: [{ label: "Desk", message: "turn off desk" }] }) };
  };
  await context.sendAssistantMessage("turn off lamp");
  assert.equal(get("assistant-response").textContent, "<script>bad()</script>");
  await get("assistant-choices").children[0].listeners.click();
  assert.deepEqual(calls, ["turn off lamp", "turn off desk"]);
  assert.equal(requests.length, 1);
});

test("closing during a request clears text and ignores the late reply", async () => {
  const { context, get, refreshes } = setup();
  await context.initAssistant();
  context.openAssistant();
  let resolve;
  context.fetch = () => new Promise((done) => { resolve = done; });
  const request = context.sendAssistantMessage("turn off desk");
  await context.sendAssistantMessage("turn on desk");
  context.document.listeners.click({ target: get("page-home") });
  resolve({ ok: true, json: async () => ({ status: "ok", text: "Private calendar event" }) });
  await request;
  assert.equal(get("assistant-panel").hidden, true);
  assert.doesNotMatch(get("assistant-response").textContent, /Private/);
  assert.equal(get("assistant-send").disabled, false);
  assert.equal(refreshes(), 1);
});

test("network failure reports uncertain action without retrying", async () => {
  const { context, get } = setup();
  let calls = 0;
  context.fetch = async () => { calls += 1; throw new Error("offline"); };
  await context.sendAssistantMessage("turn off desk");
  assert.equal(calls, 1);
  assert.equal(get("assistant-state").textContent, "BEAN / ERROR");
  assert.match(get("assistant-response").textContent, /check its state/);
});

test("voice transcription immediately sends device and room commands", async () => {
  const { context, requests } = setup();
  let callbacks;
  context.BeanVoice = class {
    constructor(options) { callbacks = options; }
    init() {}
    cancel() {}
    async speak() {}
  };
  await context.initAssistant();
  await callbacks.onTranscript("Turn off Smart Plug");
  await callbacks.onTranscript("Turn off bedroom lights");
  assert.deepEqual(requests.filter(request => request.options?.method === "POST").map(request => JSON.parse(request.options.body).message), [
    "Turn off Smart Plug", "Turn off bedroom lights",
  ]);
});

test("closing the panel keeps wake enabled and a wake reopens it without toggling it shut", async () => {
  const { context, get } = setup();
  let wakeCallbacks, disables = 0, starts = 0;
  context.BeanVoice = class {
    hint = {};
    init() {}
    cancel() { this.busy = false; }
    start() { this.busy = true; starts++; }
  };
  context.BeanWake = class {
    constructor(options) { wakeCallbacks = options; }
    init() {}
    disable() { disables++; }
    resume() {}
  };
  await context.initAssistant();
  context.openAssistant();
  context.document.listeners.click({ target: get("page-home") });
  assert.equal(disables, 0);
  assert.equal(get("assistant-panel").hidden, true);
  assert.equal(wakeCallbacks.canListen(), true);
  wakeCallbacks.onWake();
  assert.equal(get("assistant-panel").hidden, false);
  assert.equal(get("bean-mascot").attributes["aria-expanded"], "true");
  assert.equal(starts, 1);
  assert.equal(wakeCallbacks.canListen(), false);
  // Idempotent panel opening: a wake never closes an already open panel.
  wakeCallbacks.onWake();
  assert.equal(get("assistant-panel").hidden, false);
  get("assistant-stop-voice").listeners.click();
  assert.equal(disables, 1);
});

test("wake pauses for Settings overlays but not a closed assistant panel", async () => {
  const { context } = setup();
  let wakeCallbacks;
  context.BeanVoice = class { init() {} };
  context.BeanWake = class {
    constructor(options) { wakeCallbacks = options; }
    init() {}
  };
  await context.initAssistant();
  assert.equal(wakeCallbacks.canListen(), true);
  context.document.querySelector = () => ({});
  assert.equal(wakeCallbacks.canListen(), false);
  context.document.querySelector = () => null;
  assert.equal(wakeCallbacks.canListen(), true);
});

test("reply playback allows wake interruption but command capture remains exclusive", async () => {
  const { context } = setup();
  let voice, voiceCallbacks, wakeCallbacks, resumes = 0, lastResume;
  context.BeanVoice = class {
    constructor(options) { voice = this; voiceCallbacks = options; }
    init() {}
    cancel() { this.audio = null; voiceCallbacks.onState("READY"); }
    async speak() { this.audio = {}; }
    start() { this.cancel(); this.busy = true; this.recording = {}; }
  };
  context.BeanWake = class {
    constructor(options) { wakeCallbacks = options; }
    init() {}
    resume(options) { resumes++; lastResume = options; }
  };
  await context.initAssistant();
  await context.sendAssistantMessage("What time is it?");
  assert.ok(resumes > 0);
  assert.equal(lastResume.immediate, true);
  assert.equal(wakeCallbacks.canListen(), true, "reply playback must allow wake capture");
  const beforePlaybackEnd = resumes;
  voice.cancel();
  assert.equal(resumes, beforePlaybackEnd + 1);
  assert.equal(wakeCallbacks.canListen(), true);
  await context.sendAssistantMessage("Weather tomorrow?");
  assert.ok(voice.audio);
  wakeCallbacks.onWake();
  assert.equal(voice.audio, null, "wake stops the old spoken reply");
  assert.ok(voice.recording, "wake starts the new command recording");
  assert.equal(wakeCallbacks.canListen(), false);
  voice.recording = null;
  voice.busy = false;
  voice.controller = new AbortController();
  assert.equal(wakeCallbacks.canListen(), false, "recognition must still suppress wake capture");
});
