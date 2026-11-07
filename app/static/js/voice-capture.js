/* Local PCM capture: no browser/cloud speech-recognition API. */
class BeanPCMRecorder extends AudioWorkletProcessor {
  constructor() {
    super();
    this.buffer = new Float32Array(512);
    this.used = 0;
  }

  process(inputs) {
    const channel = inputs[0]?.[0];
    if (channel) {
      for (const sample of channel) {
        this.buffer[this.used++] = sample;
        if (this.used === this.buffer.length) {
          this.port.postMessage(this.buffer);
          this.used = 0;
        }
      }
    }
    return true; // Output stays silent; microphone never feeds the speaker.
  }
}
registerProcessor("bean-pcm-recorder", BeanPCMRecorder);
