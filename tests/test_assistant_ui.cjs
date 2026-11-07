const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { test } = require("node:test");

const source = fs.readFileSync(path.join(__dirname, "../app/static/js/app.js"), "utf8");
const code = source.slice(source.indexOf("// ---------- optional text assistant"), source.indexOf("// ---------- boot"));

function setup(enabled = true) {
  const elements = new Map();
  function element() {
    return {
      hidden: false, disabled: false, value: "", textContent: "", children: [],
      listeners: {}, attributes: {}, classes: new Set(),
      get classList() { return { add: (name) => this.classes.add(name) }; },
      replaceChildren() { this.children = []; },
      appendChild(child) { this.children.push(child); },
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
    document: { getElementById: get, createElement: element, querySelectorAll: () => [] },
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
  let resolve;
  context.fetch = () => new Promise((done) => { resolve = done; });
  const request = context.sendAssistantMessage("turn off desk");
  await context.sendAssistantMessage("turn on desk");
  context.closeAssistant();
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
