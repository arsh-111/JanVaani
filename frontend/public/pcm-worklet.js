// AudioWorklet: downsample the mic to 16 kHz mono 16-bit PCM and post ~100 ms chunks + an RMS level.
class PcmWorklet extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ratio = sampleRate / 16000;
    this.pos = 0;
    this.out = new Int16Array(1600);
    this.n = 0;
    this.sumSq = 0;
  }
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (!ch) return true;
    for (let i = 0; i < ch.length; i++) this.sumSq += ch[i] * ch[i];
    // simple decimation with averaging (anti-alias-ish) to 16 kHz
    while (this.pos < ch.length) {
      const start = Math.floor(this.pos);
      const end = Math.min(ch.length, Math.floor(this.pos + this.ratio));
      let acc = 0;
      for (let j = start; j < Math.max(end, start + 1); j++) acc += ch[j];
      const s = Math.max(-1, Math.min(1, acc / Math.max(1, end - start)));
      this.out[this.n++] = s < 0 ? s * 0x8000 : s * 0x7fff;
      if (this.n === this.out.length) {
        const rms = Math.sqrt(this.sumSq / (this.out.length * this.ratio));
        this.port.postMessage({ pcm: this.out.buffer.slice(0), rms });
        this.n = 0;
        this.sumSq = 0;
      }
      this.pos += this.ratio;
    }
    this.pos -= ch.length;
    return true;
  }
}
registerProcessor("pcm-worklet", PcmWorklet);
