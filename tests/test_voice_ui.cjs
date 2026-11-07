const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const { test } = require("node:test");

function setup() {
  const elements = new Map();
  function get(id) {
    if (!elements.has(id)) elements.set(id, {
      hidden: true, checked: false, disabled: false, textContent: "", listeners: {},
      addEventListener(name, fn) { this.listeners[name] = fn; }, setAttribute() {},
    });
    return elements.get(id);
  }
  const states = [], transcripts = [];
  const context = vm.createContext({
    document: { getElementById: get, addEventListener() {} },
    addEventListener() {}, isSecureContext: true,
    navigator: { mediaDevices: { getUserMedia: async () => { throw new Error("No mic"); } } },
    setTimeout, clearTimeout, AbortController, Blob, URL, Float32Array,
    fetch: async () => ({ ok: true, json: async () => ({ text: "Time", confirm: false }) }),
  });
  vm.runInContext(fs.readFileSync("app/static/js/voice.js", "utf8"), context);
  const voice = new context.BeanVoice({
    onState: state => states.push(state), canRecord: () => true,
    onTranscript: (text) => transcripts.push({ text }),
  });
  voice.init({ enabled: true, stt: true, tts: true });
  return { context, voice, states, transcripts, get };
}

test("initialization never opens microphone; insecure origins disable TALK", () => {
  const { context, voice, get } = setup();
  assert.equal(voice.recording, null);
  assert.equal(get("assistant-record").disabled, false);
  context.isSecureContext = false;
  voice.init({ enabled: true, stt: true, tts: true });
  assert.equal(get("assistant-record").disabled, true);
  assert.match(get("assistant-voice-hint").textContent, /localhost or HTTPS/);
});

test("microphone denial releases busy state and keeps typing available", async () => {
  const { voice, states, get } = setup();
  await voice.start();
  assert.equal(voice.busy, false);
  assert.equal(states.at(-1), "ERROR");
  assert.match(get("assistant-voice-hint").textContent, /still type/);
});

test("late microphone permission after cancellation immediately stops tracks", async () => {
  const { context, voice } = setup();
  let resolve, stopped = false;
  context.navigator.mediaDevices.getUserMedia = () => new Promise(done => { resolve = done; });
  const pending = voice.start();
  voice.cancel();
  resolve({ getTracks: () => [{ stop() { stopped = true; } }] });
  await pending;
  assert.equal(stopped, true);
  assert.equal(voice.recording, null);
  assert.equal(voice.busy, false);
});

function recording() {
  return {
    frames: 4000, chunks: [new Float32Array(4000)],
    context: { sampleRate: 16000, close: async () => {} },
    stream: { getTracks: () => [{ stop() {} }] },
  };
}

function pauseDetector() {
  const { context } = setup();
  const captured = recording();
  return (seconds, volume = 0) => context.BeanVoice.pauseComplete(
    captured, new Float32Array(Math.round(16000 * seconds)).fill(volume),
  );
}

test("initial silence and a brief click do not arm pause submission", () => {
  const detect = pauseDetector();
  assert.equal(detect(3), false);
  assert.equal(detect(0.03, 0.1), false);
  assert.equal(detect(3), false);
});

test("two seconds of silence after speech completes the request", () => {
  const detect = pauseDetector();
  assert.equal(detect(0.3, 0.04), false);
  assert.equal(detect(1.9), false);
  assert.equal(detect(0.1), true);
});

test("speaking again resets the pause countdown", () => {
  const detect = pauseDetector();
  assert.equal(detect(0.3, 0.04), false);
  assert.equal(detect(1.5), false);
  assert.equal(detect(0.2, 0.04), false);
  assert.equal(detect(1.5), false);
  assert.equal(detect(0.5), true);
});

test("quiet background audio counts as a pause, sustained noise does not", () => {
  const detect = pauseDetector();
  assert.equal(detect(0.3, 0.04), false);
  assert.equal(detect(2, 0.02), false);
  assert.equal(detect(2, 0.002), true);
});

async function captureSetup() {
  const result = setup();
  let node, stopped = 0;
  result.context.navigator.mediaDevices.getUserMedia = async () => ({
    getTracks: () => [{ stop() { stopped++; } }],
  });
  result.context.AudioContext = class {
    sampleRate = 16000;
    audioWorklet = { addModule: async () => {} };
    createMediaStreamSource() { return { connect() {}, disconnect() {} }; }
    async resume() {}
    async close() {}
  };
  result.context.AudioWorkletNode = class {
    port = {};
    constructor() { node = this; }
    connect() {}
    disconnect() {}
  };
  await result.voice.start();
  return {
    ...result, stopped: () => stopped,
    chunk: (volume) => node.port.onmessage({ data: new Float32Array(512).fill(volume) }),
  };
}

test("automatic pause submission releases the microphone and sends exactly once", async () => {
  const { voice, context, chunk, stopped, transcripts } = await captureSetup();
  let requests = 0;
  context.fetch = async () => {
    requests++;
    return { ok: true, json: async () => ({ text: "Time", confirm: false }) };
  };
  try {
    for (let i = 0; i < 10; i++) chunk(0.04);
    for (let i = 0; i < 80; i++) chunk(0);
    await voice.finish(); // A simultaneous DONE click must not duplicate it.
    await new Promise(setImmediate);
    assert.equal(stopped(), 1);
    assert.equal(voice.recording, null);
    assert.equal(requests, 1);
    assert.deepEqual(transcripts, [{ text: "Time" }]);
  } finally {
    voice.cancel();
  }
});

test("STOP prevents queued audio from triggering automatic submission", async () => {
  const { voice, chunk, transcripts } = await captureSetup();
  for (let i = 0; i < 10; i++) chunk(0.04);
  voice.cancel();
  for (let i = 0; i < 80; i++) chunk(0);
  await new Promise(setImmediate);
  assert.equal(transcripts.length, 0);
});

test("WAV encoder emits bounded mono 16-bit PCM", async () => {
  const { context } = setup();
  const blob = context.BeanVoice.wav(recording());
  const view = new DataView(await blob.arrayBuffer());
  assert.equal(blob.size, 8044);
  assert.equal(view.getUint16(22, true), 1);
  assert.equal(view.getUint32(24, true), 16000);
  assert.equal(view.getUint16(34, true), 16);
});

test("cancelled recognition cannot send a late command", async () => {
  const { voice, transcripts, context } = setup();
  let resolve;
  context.fetch = () => new Promise(done => { resolve = done; });
  voice.recording = recording();
  voice.busy = true;
  const pending = voice.finish();
  voice.cancel();
  resolve({ ok: true, json: async () => ({ text: "Turn off Smart Plug", confirm: true }) });
  await pending;
  assert.equal(transcripts.length, 0);
});

test("device transcript is submitted without a review step", async () => {
  const { voice, transcripts, context, get } = setup();
  context.fetch = async () => ({ ok: true, json: async () => ({ text: "Turn off Smart Plug", confirm: false }) });
  voice.recording = recording();
  await voice.finish();
  assert.deepEqual(transcripts, [{ text: "Turn off Smart Plug" }]);
  assert.equal(get("assistant-voice-hint").textContent, "Heard: Turn off Smart Plug");
});

test("speech failure keeps response text untouched; muted replies make no request", async () => {
  const { voice, context, get } = setup();
  get("assistant-response").textContent = "The plug is off.";
  let requests = 0;
  context.fetch = async () => { requests++; throw new Error("offline"); };
  await voice.speak("The plug is off.");
  assert.equal(get("assistant-response").textContent, "The plug is off.");
  assert.match(get("assistant-voice-hint").textContent, /still on screen/);
  voice.spoken.checked = false;
  await voice.speak("Time");
  assert.equal(requests, 1);
});

test("starting a command interrupts playback and ignores its late ended event", async () => {
  const { voice, context, states } = await captureSetup();
  voice.cancel();
  let paused = 0, revoked = 0;
  context.URL = { createObjectURL: () => "blob:reply", revokeObjectURL() { revoked++; } };
  context.Audio = class {
    async play() {}
    pause() { paused++; }
    removeAttribute() {}
    load() {}
  };
  context.fetch = async () => ({ ok: true, blob: async () => new Blob(["audio"]) });
  try {
    await voice.speak("Here is your forecast.");
    assert.equal(states.at(-1), "SPEAKING");
    const oldAudio = voice.audio;
    await voice.start();
    assert.equal(paused, 1);
    assert.equal(revoked, 1);
    assert.equal(voice.audio, null);
    assert.equal(states.at(-1), "LISTENING");
    const newRecording = voice.recording;
    assert.ok(newRecording);
    oldAudio.onended();
    assert.equal(voice.recording, newRecording);
    assert.equal(voice.busy, true);
  } finally {
    voice.cancel();
  }
});
