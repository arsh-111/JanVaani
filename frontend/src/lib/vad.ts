// Speech gate for streaming STT: only audio around speech is sent to the server (and on to Sarvam, which bills
// per second of audio received). Pauses between questions are not sent.
//
// Accuracy first:
//  - adaptive threshold: tracks the background-noise floor (rises slowly, falls fast) so a fan or street noise
//    raises the bar without a fixed quiet-room threshold;
//  - PRE-ROLL: the last `preRollMs` of audio before speech is detected is sent first, so word onsets are never cut;
//  - HANGOVER: streaming continues for `hangoverMs` after the level drops, so short pauses inside a sentence and
//    sentence ends are kept. It must be longer than Sarvam's end-of-utterance silence (SARVAM_SILENCE_MS = 600 ms),
//    so Sarvam still hears the silence it uses to finalise the utterance;
//  - TAIL: when the gate closes, `tailMs` of digital silence is appended so Sarvam's VAD always closes the turn
//    (the realtime API has no flush in VAD endpointing mode).
// Pure logic (no Web Audio): fed 100 ms PCM chunks + their RMS, returns the chunks to send now.

export interface GateOptions {
  chunkMs: number; // duration of one chunk
  preRollMs: number;
  hangoverMs: number;
  tailMs: number;
  minThreshold: number; // never treat audio quieter than this as speech
  factor: number; // speech = level above noiseFloor * factor
  releaseRatio: number; // hysteresis: while open, "still speaking" above threshold * releaseRatio
}

export const DEFAULT_GATE: GateOptions = {
  chunkMs: 100, preRollMs: 400, hangoverMs: 1000, tailMs: 300, minThreshold: 0.006, factor: 2.5, releaseRatio: 0.6,
};

export class SpeechGate {
  readonly o: GateOptions;
  private open = false;
  private ring: ArrayBuffer[] = [];
  private sinceVoiceMs = 0;
  private floor: number | null = null;
  private recent: number[] = []; // levels of the last few seconds (steady-noise detection while open)
  capturedMs = 0;
  sentMs = 0;

  constructor(opts: Partial<GateOptions> = {}) {
    const given = Object.fromEntries(Object.entries(opts).filter(([, v]) => typeof v === "number" && Number.isFinite(v)));
    this.o = { ...DEFAULT_GATE, ...given };
  }

  get isOpen(): boolean { return this.open; }
  get noiseFloor(): number { return this.floor ?? 0; }
  get threshold(): number { return Math.max(this.o.minThreshold, (this.floor ?? 0) * this.o.factor); }

  /** Feed one captured chunk; returns what to send now (possibly nothing, or pre-roll + chunk, or chunk + tail). */
  push(pcm: ArrayBuffer, rms: number): ArrayBuffer[] {
    this.capturedMs += this.o.chunkMs;
    this.recent.push(rms);
    if (this.recent.length > 30) this.recent.shift();
    // start low: the ASHA may already be talking when the mic opens, and that must not become the "noise"
    if (this.floor === null) this.floor = Math.min(rms, this.o.minThreshold / this.o.factor);
    const thr = this.threshold;
    const out: ArrayBuffer[] = [];
    if (!this.open) {
      if (rms > thr) {
        this.open = true;
        this.sinceVoiceMs = 0;
        out.push(...this.ring, pcm); // pre-roll first, so the start of the word is kept
        this.ring = [];
      } else {
        this.learnFloor(rms);
        this.ring.push(pcm);
        const keep = Math.max(0, Math.round(this.o.preRollMs / this.o.chunkMs));
        while (this.ring.length > keep) this.ring.shift();
      }
    } else {
      out.push(pcm);
      this.followSteadyNoise();
      if (rms > thr * this.o.releaseRatio) this.sinceVoiceMs = 0;
      else this.sinceVoiceMs += this.o.chunkMs;
      if (this.sinceVoiceMs >= this.o.hangoverMs) {
        this.open = false;
        out.push(...this.tail(pcm.byteLength));
      }
    }
    for (const c of out) this.sentMs += this.o.chunkMs * (c.byteLength / pcm.byteLength);
    return out;
  }

  /** JanVaani is speaking (or the mic is paused): close without a tail and forget the pre-roll (our own voice). */
  mute(): void {
    this.open = false;
    this.ring = [];
    this.sinceVoiceMs = 0;
  }

  /** While open: real speech has gaps, steady noise does not. The quietest level of the last 3 s is a noise
   *  estimate; let the floor rise slowly towards it so a fan or generator cannot hold the gate open forever. */
  private followSteadyNoise(): void {
    if (this.recent.length < 30 || this.floor === null) return;
    const quietest = Math.min(...this.recent);
    if (quietest > this.floor) this.floor += 0.02 * (quietest - this.floor);
  }

  private learnFloor(rms: number): void {
    if (this.floor === null) return;
    // falls quickly (noise stopped), rises slowly (a single loud chunk does not deafen the gate)
    const a = rms < this.floor ? 0.3 : 0.02;
    this.floor += a * (rms - this.floor);
  }

  private tail(chunkBytes: number): ArrayBuffer[] {
    const n = Math.round(this.o.tailMs / this.o.chunkMs);
    return Array.from({ length: n }, () => new ArrayBuffer(chunkBytes)); // zero samples = digital silence
  }
}
