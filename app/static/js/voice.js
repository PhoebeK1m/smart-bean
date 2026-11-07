/* Optional local voice UI. All recordings and playback URLs are ephemeral. */
globalThis.BeanVoice = class BeanVoice {
  constructor({ onState, onTranscript, canRecord }) {
    this.onState = onState;
    this.onTranscript = onTranscript;
    this.canRecord = canRecord;
    this.version = 0;
    this.busy = false;
    this.recording = null;
    this.controller = null;
    this.audio = null;
    this.audioURL = null;
    this.button = document.getElementById("assistant-record");
    this.stop = document.getElementById("assistant-stop-voice");
    this.hint = document.getElementById("assistant-voice-hint");
    this.spoken = document.getElementById("assistant-spoken");
  }

  init(config) {
    if (!config?.enabled) return;
    document.getElementById("assistant-voice").hidden = false;
    this.spoken.disabled = !config.tts;
    this.spoken.checked = !!config.tts;
    this.button.disabled = !config.stt || !globalThis.isSecureContext || !navigator.mediaDevices?.getUserMedia;
    this.hint.textContent = this.button.disabled
      ? "Voice needs local models, microphone permission, and localhost or HTTPS. Text still works."
      : "Tap TALK and speak; a 2-second pause sends and runs the request. DONE also works.";
    this.button.addEventListener("click", () => this.recording ? this.finish() : this.start());
    this.stop.addEventListener("click", () => this.cancel());
    this.spoken.addEventListener("change", () => { if (!this.spoken.checked) this.cancel(); });
    document.addEventListener("visibilitychange", () => { if (document.hidden) this.cancel(); });
    globalThis.addEventListener("pagehide", () => this.cancel());
  }

  releaseRecording() {
    const recording = this.recording;
    this.recording = null;
    if (recording) {
      clearTimeout(recording.timer);
      recording.stream.getTracks().forEach((track) => track.stop());
      recording.node?.disconnect();
      recording.source?.disconnect();
      recording.context?.close().catch(() => {});
    }
    this.button.textContent = "TALK";
    this.button.setAttribute("aria-pressed", "false");
    return recording;
  }

  cancel() {
    this.version += 1;
    this.releaseRecording();
    this.controller?.abort();
    this.controller = null;
    if (this.audio) {
      this.audio.pause();
      this.audio.removeAttribute("src");
      this.audio.load();
      this.audio = null;
    }
    if (this.audioURL) URL.revokeObjectURL(this.audioURL);
    this.audioURL = null;
    this.busy = false;
    this.stop.hidden = true;
    this.onState("READY");
  }

  async start() {
    if (!this.canRecord() || this.busy) return;
    this.cancel();
    const version = this.version;
    this.busy = true;
    this.stop.hidden = false;
    this.hint.textContent = "Waiting for microphone permission…";
    // A permission prompt cannot be aborted; late permission is immediately released.
    const permissionTimer = setTimeout(() => {
      if (version === this.version) {
        this.cancel();
        this.hint.textContent = "Microphone permission timed out. Try again or type.";
      }
    }, 15000);
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
      });
      if (version !== this.version) {
        stream.getTracks().forEach((track) => track.stop());
        return;
      }
      clearTimeout(permissionTimer);
      const recording = { stream, chunks: [], frames: 0 };
      this.recording = recording;
      recording.timer = setTimeout(() => {
        if (version === this.version) {
          this.cancel();
          this.hint.textContent = "Microphone setup timed out. You can still type.";
        }
      }, 15000);
      recording.context = new AudioContext({ sampleRate: 16000 });
      await recording.context.audioWorklet.addModule("/js/voice-capture.js?v=voice-1");
      if (version !== this.version) return;
      recording.source = recording.context.createMediaStreamSource(stream);
      recording.node = new AudioWorkletNode(recording.context, "bean-pcm-recorder", {
        channelCount: 1, channelCountMode: "explicit",
      });
      recording.node.port.onmessage = ({ data }) => {
        if (this.recording !== recording) return;
        const room = 15 * recording.context.sampleRate - recording.frames;
        if (room <= 0) return;
        const chunk = data.slice(0, room);
        recording.chunks.push(chunk);
        recording.frames += chunk.length;
        if (BeanVoice.pauseComplete(recording, chunk)) this.finish();
      };
      recording.source.connect(recording.node);
      recording.node.connect(recording.context.destination);
      await recording.context.resume();
      if (version !== this.version) return;
      clearTimeout(recording.timer);
      recording.timer = setTimeout(() => {
        if (this.recording !== recording) return;
        if (recording.pause?.heardSpeech) {
          this.finish();
        } else {
          this.cancel();
          this.hint.textContent = "No speech detected. Try again, or tap DONE manually for a quiet voice.";
        }
      }, 15000);
      this.button.textContent = "DONE";
      this.button.setAttribute("aria-pressed", "true");
      this.hint.textContent = "Listening locally. Pause for 2 seconds to send, DONE to send now, or STOP to discard.";
      this.onState("LISTENING");
    } catch (_) {
      if (version !== this.version) return;
      this.cancel();
      this.hint.textContent = "Microphone unavailable or permission denied. You can still type.";
      this.onState("ERROR");
    } finally {
      clearTimeout(permissionTimer);
    }
  }

  static pauseComplete(recording, chunk) {
    // Lightweight local energy gate, not a speech-recognition model. Require
    // sustained sound so a click doesn't arm automatic submission.
    const state = recording.pause ??= { speechFrames: 0, quietFrames: 0, heardSpeech: false };
    let energy = 0;
    for (const sample of chunk) energy += sample * sample;
    const audible = chunk.length > 0 && Math.sqrt(energy / chunk.length) >= 0.012;
    const rate = recording.context.sampleRate;
    if (audible) {
      state.speechFrames += chunk.length;
      state.quietFrames = 0;
      if (state.speechFrames >= rate * 0.2) state.heardSpeech = true;
    } else {
      if (!state.heardSpeech) state.speechFrames = 0;
      state.quietFrames += chunk.length;
    }
    // Measure captured samples, not main-thread timers, to avoid premature
    // submission when the browser delivers audio chunks late.
    return state.heardSpeech && state.quietFrames >= rate * 2;
  }

  static wav(recording) {
    const data = new ArrayBuffer(44 + recording.frames * 2);
    const view = new DataView(data);
    const label = (offset, text) => [...text].forEach((c, i) => view.setUint8(offset + i, c.charCodeAt(0)));
    label(0, "RIFF"); view.setUint32(4, data.byteLength - 8, true); label(8, "WAVE");
    label(12, "fmt "); view.setUint32(16, 16, true); view.setUint16(20, 1, true);
    view.setUint16(22, 1, true); view.setUint32(24, recording.context.sampleRate, true);
    view.setUint32(28, recording.context.sampleRate * 2, true);
    view.setUint16(32, 2, true); view.setUint16(34, 16, true);
    label(36, "data"); view.setUint32(40, recording.frames * 2, true);
    let offset = 44;
    for (const chunk of recording.chunks) {
      for (const sample of chunk) {
        view.setInt16(offset, Math.round(Math.max(-1, Math.min(1, sample)) * 32767), true);
        offset += 2;
      }
    }
    return new Blob([data], { type: "audio/wav" });
  }

  async request(path, body, type) {
    const controller = new AbortController();
    this.controller = controller;
    const timer = setTimeout(() => controller.abort(), 100000);
    try {
      const response = await fetch(`/api/assistant/v1/${path}`, {
        method: "POST", headers: { "Content-Type": type }, body, signal: controller.signal,
      });
      if (!response.ok) {
        const result = await response.json();
        throw new Error(typeof result.detail === "string" ? result.detail : "Local speech unavailable.");
      }
      // Keep the deadline active until the response body is read too.
      return path === "speak" ? await response.blob() : await response.json();
    } finally {
      clearTimeout(timer);
      if (this.controller === controller) this.controller = null;
    }
  }

  async finish() {
    const recording = this.releaseRecording();
    if (!recording) return;
    const version = this.version;
    try {
      this.onState("PROCESSING");
      const result = await this.request("transcribe", BeanVoice.wav(recording), "audio/wav");
      if (version !== this.version) return;
      this.busy = false;
      this.stop.hidden = true;
      this.onState("READY");
      this.hint.textContent = "Heard: " + result.text;
      await this.onTranscript(result.text);
    } catch (error) {
      if (version !== this.version) return;
      this.hint.textContent = error.name === "AbortError" ? "Speech timed out. No command was sent." : error.message;
      this.onState("ERROR");
    } finally {
      if (version === this.version) {
        this.busy = false;
        this.stop.hidden = true;
      }
    }
  }

  async speak(text) {
    if (!this.spoken.checked) return;
    this.cancel();
    const version = this.version;
    this.stop.hidden = false;
    this.onState("PROCESSING");
    try {
      const spoken = text.length > 1200 ? text.slice(0, 1100) + ". The rest is on screen." : text;
      const blob = await this.request("speak", JSON.stringify({ text: spoken }), "application/json");
      if (version !== this.version) return;
      this.audioURL = URL.createObjectURL(blob);
      this.audio = new Audio(this.audioURL);
      this.audio.onended = () => { if (version === this.version) this.cancel(); };
      this.audio.onerror = () => {
        if (version === this.version) {
          this.cancel();
          this.hint.textContent = "Playback failed. The response is still on screen.";
        }
      };
      await this.audio.play();
      if (version === this.version) this.onState("SPEAKING");
    } catch (_) {
      if (version !== this.version) return;
      this.cancel();
      this.hint.textContent = "Speech or playback unavailable. The response is still on screen.";
    }
  }
};
