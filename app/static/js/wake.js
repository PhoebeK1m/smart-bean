/* Explicit opt-in only; raw PCM stays between this browser and local Bean. */
globalThis.BeanWake = class BeanWake {
  constructor({ canListen, onWake }) {
    this.canListen = canListen;
    this.onWake = onWake;
    this.checkbox = document.getElementById("assistant-wake-enabled");
    this.hint = document.getElementById("assistant-wake-status");
    this.indicator = document.getElementById("assistant-wake-indicator");
    this.version = 0;
    this.nextStart = 0;
    this.active = false;
    this.starting = false;
  }

  init(config) {
    this.checkbox.checked = false;
    this.checkbox.disabled = !config?.enabled || !config.wake || !config.stt || !globalThis.isSecureContext || !navigator.mediaDevices?.getUserMedia;
    this.setStatus(this.checkbox.disabled ? "Wake unavailable; install its model or use TALK." : "Wake off. Enable to keep the microphone listening locally.", "MIC OFF · TURN ON");
    if (!config?.enabled) return;
    document.getElementById("assistant-wake").hidden = false;
    this.indicator.addEventListener("click", () => this.checkbox.checked ? this.disable() : this.enable());
    this.checkbox.addEventListener("change", () => {
      if (!this.checkbox.checked) return this.disable();
      this.enable();
    });
    document.addEventListener("visibilitychange", () => {
      if (!this.checkbox.checked) return;
      if (document.hidden) {
        this.pause();
        this.setStatus("Wake paused while the browser tab is hidden.", "WAKE PAUSED · OFF");
      } else {
        this.tick();
      }
    });
    globalThis.addEventListener("pagehide", () => this.disable());
  }

  enable() {
    if (this.checkbox.disabled) return;
    this.checkbox.checked = true;
    this.nextStart = 0;
    this.resume();
  }

  resume({ immediate = false } = {}) {
    if (!this.checkbox.checked) return;
    // Playback must be interruptible without waiting for the echo cooldown.
    if (immediate) this.nextStart = 0;
    if (!this.interval) this.interval = setInterval(() => this.tick(), 500);
    this.tick();
  }

  setStatus(message, label) {
    this.hint.textContent = message;
    this.indicator.hidden = false;
    this.indicator.disabled = this.checkbox.disabled;
    this.indicator.textContent = this.checkbox.disabled ? "MIC UNAVAILABLE" : this.checkbox.checked ? label : "MIC OFF · TURN ON";
    this.indicator.setAttribute("aria-pressed", String(this.checkbox.checked));
    this.indicator.setAttribute("aria-label", this.checkbox.checked ? "Disable Hey Bean listening" : "Enable Hey Bean listening");
    this.indicator.title = message;
  }

  pause() {
    this.version++;
    clearTimeout(this.deadline);
    clearTimeout(this.renewal);
    this.stream?.getTracks().forEach(track => track.stop());
    this.node?.disconnect();
    this.source?.disconnect();
    this.context?.close().catch(() => {});
    this.socket?.close();
    this.stream = this.node = this.source = this.context = this.socket = null;
    this.active = this.starting = false;
    this.nextStart = Date.now() + 1500; // Brief cooldown between capture sessions.
    if (this.checkbox.checked) this.setStatus("Wake paused.", "WAKE PAUSED · OFF");
  }

  disable(message = "Wake off. Microphone released.") {
    clearInterval(this.interval);
    this.interval = null;
    this.checkbox.checked = false;
    this.pause();
    this.setStatus(message, "WAKE OFF");
  }

  tick() {
    if (!this.checkbox.checked || document.hidden) return;
    if (!this.canListen()) {
      if (this.active || this.starting) this.pause();
      this.nextStart = Date.now() + 1500;
      this.setStatus("Wake paused while Bean handles your request or an overlay is open.", "WAKE PAUSED · OFF");
      return;
    }
    if (!this.active && !this.starting && Date.now() >= this.nextStart) this.start();
  }

  async start() {
    this.starting = true;
    const version = ++this.version;
    this.setStatus("Starting local wake listening…", "WAKE STARTING · OFF");
    this.deadline = setTimeout(() => {
      if (this.version === version) this.disable("Wake setup timed out. TALK still works.");
    }, 15000);
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true } });
      if (this.version !== version) {
        stream.getTracks().forEach(track => track.stop());
        return;
      }
      this.stream = stream;
      const context = this.context = new AudioContext({ sampleRate: 16000 });
      await context.audioWorklet.addModule("/js/voice-capture.js?v=voice-1");
      if (this.version !== version) return;
      if (context.sampleRate !== 16000) throw new Error("Unsupported sample rate");
      const socket = this.socket = new WebSocket(`${location.protocol === "https:" ? "wss:" : "ws:"}//${location.host}/api/assistant/v1/wake`);
      this.node = new AudioWorkletNode(context, "bean-pcm-recorder", { channelCount: 1, channelCountMode: "explicit" });
      this.source = context.createMediaStreamSource(stream);
      this.node.port.onmessage = ({ data }) => {
        if (this.version !== version || !this.active || !this.canListen()) return;
        if (socket.readyState !== WebSocket.OPEN || socket.bufferedAmount > 32000) {
          this.disable("Wake connection stalled. TALK still works.");
          return;
        }
        const pcm = new ArrayBuffer(data.length * 2);
        const view = new DataView(pcm);
        data.forEach((sample, i) => view.setInt16(i * 2, Math.round(Math.max(-1, Math.min(1, sample)) * 32767), true));
        socket.send(pcm);
      };
      socket.onmessage = ({ data }) => {
        if (this.version !== version) return;
        let event;
        try { event = JSON.parse(data).event; } catch (_) { this.disable("Wake connection failed."); return; }
        if (event === "ready") {
          clearTimeout(this.deadline);
          this.active = true;
          this.starting = false;
          this.setStatus('MIC ON — say “Hey Bean”, wait for LISTENING, then speak.', "MIC ON · WAKE OFF");
          // Renew before the backend's 30-minute worker deadline. Keep the
          // user's opt-in, but release each old worker/microphone before rearming.
          this.renewal = setTimeout(() => {
            if (this.version === version && this.checkbox.checked) {
              this.pause();
              this.setStatus("Renewing local wake listening…", "WAKE RECONNECTING · OFF");
            }
          }, 25 * 60 * 1000);
        } else if (event === "wake" && this.active) {
          const acceptWake = this.canListen();
          // The worker exits after detection even if another request just
          // started. Retire this socket without clearing the user's opt-in.
          this.pause();
          if (acceptWake) {
            this.setStatus("Hey Bean detected. Starting your request…", "WAKE PAUSED · OFF");
            this.onWake();
          }
        }
      };
      socket.onclose = socket.onerror = () => {
        if (this.version === version) this.disable("Wake stopped or disconnected. Enable it again, or use TALK.");
      };
      this.source.connect(this.node);
      this.node.connect(context.destination);
      await context.resume();
    } catch (_) {
      if (this.version === version) this.disable("Wake microphone unavailable. TALK and typing still work.");
    }
  }
};
