// Mic capture in the page (the site asks the person for microphone access once). Two things run together:
// raw audio for the server's speech provider (Sarvam), cut into phrases at pauses so each one can be filled while
// the person keeps talking, and the browser's own speech recognition, used only when the server has no speech
// provider (the same fallback order as the JanVaani app).

const RATE = 16000;
const MAX_SECONDS = 300;
const BCP47: Record<string, string> = { mr: "mr-IN", hi: "hi-IN", en: "en-IN" };

type SR = { lang: string; continuous: boolean; interimResults: boolean; start(): void; stop(): void; abort(): void;
  onresult: ((e: { resultIndex: number; results: ArrayLike<ArrayLike<{ transcript: string }> & { isFinal: boolean }> }) => void) | null;
  onend: (() => void) | null; onerror: ((e: { error: string }) => void) | null };

export class Recorder {
  private stream?: MediaStream;
  private ctx?: AudioContext;
  private node?: ScriptProcessorNode;
  private chunks: Float32Array[] = [];
  private speech?: SR;
  private heard: string[] = [];
  private live = false;
  private analyser?: AnalyserNode;
  private levelBuf?: Float32Array<ArrayBuffer>;
  onLimit?: () => void;
  /** Live filling, browser speech: called with each finished phrase (after a short pause) while recording. */
  onPhrase?: (text: string, beforeSplit: boolean) => void;
  /** Live filling, server speech: each spoken phrase as a 16 kHz WAV, cut at the pause after it. */
  onSegment?: (wav: Blob) => void;
  private segmenter?: Segmenter;
  private speechDead = false;
  private splitting = false; // the browser was asked to finish its phrase now: what it returns was said before
  private rate = RATE;

  /** True when the browser's live speech recognition is running (else only the recorded clip can be used). */

  async start(lang: string): Promise<void> {
    this.stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true } });
    this.live = true;
    this.ctx = new AudioContext();
    const src = this.ctx.createMediaStreamSource(this.stream);
    // shortcut: ScriptProcessor is deprecated but needs no worklet file the page CSP could block; move to AudioWorklet if Chrome drops it
    this.node = this.ctx.createScriptProcessor(4096, 1, 1);
    let total = 0;
    const rate = (this.rate = this.ctx.sampleRate);
    this.segmenter = new Segmenter(4096 / rate);
    this.node.onaudioprocess = (e) => {
      const data = new Float32Array(e.inputBuffer.getChannelData(0));
      this.chunks.push(data);
      total += data.length;
      let sum = 0;
      for (const v of data) sum += v * v;
      this.emit(this.segmenter?.push(Math.sqrt(sum / data.length)) ?? null, rate);
      if (total > rate * MAX_SECONDS) this.onLimit?.();
    };
    src.connect(this.node);
    this.node.connect(this.ctx.destination);
    this.analyser = this.ctx.createAnalyser();
    this.analyser.fftSize = 1024;
    src.connect(this.analyser);
    this.startSpeech(lang);
  }

  private emit(seg: [number, number] | null, rate: number) {
    if (seg && this.onSegment) this.onSegment(toWav(this.chunks.slice(seg[0], seg[1]), rate));
  }

  /** The person moved to another box mid-sentence: what was said so far is finished now, as its own piece, so the
   *  words before the click and the words after it can go to different boxes. Recording goes on. */
  split() {
    this.emit(this.segmenter?.split() ?? null, this.rate);
    if (this.speech && !this.speechDead) {
      this.splitting = true;
      try { this.speech.stop(); } catch { this.splitting = false; } // onend restarts it for the words after the click
    }
  }

  /** The server does the listening: stop the browser's recognition (it also sends the voice to Google / Microsoft). */
  stopBrowserSpeech() {
    this.speechDead = true;
    try { this.speech?.abort(); } catch { /* already stopped */ }
  }

  /** The server stopped transcribing (e.g. the daily limit): the browser listens again. */
  resumeBrowserSpeech() {
    if (!this.speech || !this.live) return;
    this.speechDead = false;
    try { this.speech.start(); } catch { /* already running */ }
  }

  /** How loud the mic is right now: 0 (silence / room noise) to 1 (loud speech). Drives the widget's waveform. */
  level(): number {
    if (!this.analyser) return 0;
    const buf = (this.levelBuf ??= new Float32Array(this.analyser.fftSize));
    this.analyser.getFloatTimeDomainData(buf);
    let sum = 0;
    for (const v of buf) sum += v * v;
    return loudness(Math.sqrt(sum / buf.length));
  }

  private startSpeech(lang: string) {
    const Ctor = (globalThis as unknown as { webkitSpeechRecognition?: new () => SR; SpeechRecognition?: new () => SR });
    const Rec = Ctor.SpeechRecognition ?? Ctor.webkitSpeechRecognition;
    if (!Rec) return;
    const rec = new Rec();
    rec.lang = BCP47[lang] ?? (navigator.language || "en-IN");
    rec.continuous = true;
    rec.interimResults = false;
    rec.onresult = (e) => {
      for (let i = e.resultIndex; i < e.results.length; i++) {
        if (!e.results[i].isFinal) continue;
        const text = e.results[i][0].transcript.trim();
        if (text) { this.heard.push(text); this.onPhrase?.(text, this.splitting); }
      }
    };
    // no permission / no service: stop retrying; the recorded clip still goes to the server at the end
    rec.onerror = (e) => { if (["not-allowed", "service-not-allowed", "audio-capture", "network", "language-not-supported"].includes(e.error)) this.speechDead = true; };
    rec.onend = () => { this.splitting = false; if (this.live && !this.speechDead) try { rec.start(); } catch { /* already restarting */ } }; // Chrome stops after a pause
    try { rec.start(); this.speech = rec; } catch { /* not allowed here: server speech only */ }
  }

  /** Stop the mic. Resolves after the browser's last words are in. */
  async stop(): Promise<{ wav: Blob; browserText: string }> {
    this.live = false;
    const done = new Promise<void>((resolve) => {
      if (!this.speech || this.speechDead) return resolve(); // already ended
      const timer = setTimeout(resolve, 1500);
      this.speech.onend = () => { clearTimeout(timer); resolve(); };
      this.speech.stop();
    });
    this.node?.disconnect();
    this.stream?.getTracks().forEach((t) => t.stop());
    const rate = this.ctx?.sampleRate ?? RATE;
    this.emit(this.segmenter?.flush() ?? null, rate); // the phrase still being spoken when the person tapped stop
    await this.ctx?.close();
    await done;
    return { wav: toWav(this.chunks, rate), browserText: this.heard.join(" ").trim() };
  }

  cancel() {
    this.live = false;
    this.speech?.abort();
    this.node?.disconnect();
    this.stream?.getTracks().forEach((t) => t.stop());
    void this.ctx?.close();
  }
}

/** Finds phrases in the mic's loudness, one RMS value per audio block: speech, then a pause of `pause` seconds,
 *  gives the block range of that phrase (with a little lead-in so the first syllable is not clipped, and only `tail`
 *  seconds of the pause, since Sarvam bills every second sent). Bursts with
 *  less than `minSpeech` seconds of voice (a cough, a click) are dropped; a phrase never runs past `maxLen`. */
export class Segmenter {
  private noise = 0.01;
  private active = false;
  private start = 0;
  private voiced = 0;
  private silent = 0;
  private last = 0; // last loud block
  private floor = 0; // end of the last piece: the next one never repeats its audio (a cut mid-sentence has no pause)
  private n = 0;

  constructor(private block: number, private pause = 0.5, private minSpeech = 0.5, private maxLen = 10, private lead = 0.3,
    private tail = 0.2) {}

  push(rms: number): [number, number] | null {
    const i = this.n++;
    const loud = rms > Math.max(0.015, this.noise * 3);
    if (!loud && !this.active) this.noise = this.noise * 0.95 + rms * 0.05; // follow the room's background level
    if (loud) {
      if (!this.active) { this.active = true; this.start = Math.max(this.floor, i - Math.round(this.lead / this.block)); }
      this.voiced += this.block;
      this.silent = 0;
      this.last = i;
    } else if (this.active) {
      this.silent += this.block;
    }
    if (!this.active) return null;
    if (this.silent >= this.pause || (i + 1 - this.start) * this.block >= this.maxLen) return this.cut(i + 1);
    return null;
  }

  /** The person switched boxes: the phrase in progress ends here, even a few words (a cough-length burst is still
   *  dropped). */
  split(): [number, number] | null {
    return this.active ? this.cut(this.n, 0.15) : null;
  }

  /** Recording stopped: the phrase in progress, if it had enough voice. */
  flush(): [number, number] | null {
    return this.active ? this.cut(this.n) : null;
  }

  private cut(end: number, minSpeech = this.minSpeech): [number, number] | null {
    end = Math.min(end, this.last + 1 + Math.round(this.tail / this.block));
    const seg: [number, number] | null = this.voiced >= minSpeech ? [this.start, end] : null;
    if (seg) this.floor = end;
    this.active = false;
    this.voiced = 0;
    this.silent = 0;
    return seg;
  }
}

/** RMS amplitude -> 0..1. Below ~0.01 is room noise (flat line); normal speech (0.03-0.15) fills most of the range. */
export function loudness(rms: number): number {
  return Math.min(1, Math.max(0, (rms - 0.01) * 7));
}

/** Mono float chunks at `rate` -> 16 kHz 16-bit PCM WAV. */
export function toWav(chunks: Float32Array[], rate: number): Blob {
  const length = chunks.reduce((n, c) => n + c.length, 0);
  const ratio = rate / RATE;
  const out = new Int16Array(Math.floor(length / ratio));
  const all = new Float32Array(length);
  let o = 0;
  for (const c of chunks) { all.set(c, o); o += c.length; }
  for (let i = 0; i < out.length; i++) {
    const start = Math.floor(i * ratio), end = Math.min(length, Math.floor((i + 1) * ratio)) || start + 1;
    let sum = 0;
    for (let j = start; j < end; j++) sum += all[j];
    const v = Math.max(-1, Math.min(1, sum / Math.max(1, end - start)));
    out[i] = v < 0 ? v * 0x8000 : v * 0x7fff;
  }
  const header = new DataView(new ArrayBuffer(44));
  const str = (at: number, s: string) => [...s].forEach((ch, i) => header.setUint8(at + i, ch.charCodeAt(0)));
  str(0, "RIFF"); header.setUint32(4, 36 + out.byteLength, true); str(8, "WAVE"); str(12, "fmt ");
  header.setUint32(16, 16, true); header.setUint16(20, 1, true); header.setUint16(22, 1, true);
  header.setUint32(24, RATE, true); header.setUint32(28, RATE * 2, true); header.setUint16(32, 2, true);
  header.setUint16(34, 16, true); str(36, "data"); header.setUint32(40, out.byteLength, true);
  return new Blob([header.buffer, out.buffer], { type: "audio/wav" });
}
