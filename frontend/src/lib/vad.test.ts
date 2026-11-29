import { SpeechGate } from "./vad";

/** A 100 ms chunk; byte 0 marks which word it carries (0 = no speech). */
const chunk = (word = 0) => { const b = new ArrayBuffer(3200); new Uint8Array(b)[0] = word; return b; };
const marker = (b: ArrayBuffer) => new Uint8Array(b)[0];

/** Synthetic interview audio: [rms, word] per 100 ms. Each utterance starts with a SOFT onset chunk (quiet first
 *  syllable, below the speech threshold) so clipping would be detected. */
function interview(opts: { noise: number; speech: number; pauseS: number; utterances: number; wordsPer?: number }) {
  const out: [number, number][] = [];
  let word = 1;
  for (let u = 0; u < opts.utterances; u++) {
    for (let i = 0; i < opts.pauseS * 10; i++) out.push([opts.noise * (0.8 + 0.4 * ((i * 7) % 10) / 10), 0]);
    out.push([opts.noise * 1.3, word++]); // soft onset
    for (let w = 0; w < (opts.wordsPer ?? 8); w++) {
      out.push([opts.speech, word++]);
      if (w === 3) for (let k = 0; k < 4; k++) out.push([opts.noise, 0]); // 400 ms pause inside the sentence
    }
  }
  for (let i = 0; i < 20; i++) out.push([opts.noise, 0]);
  return out;
}

/** Fake Sarvam realtime STT with VAD endpointing: a turn ends after 600 ms of silence IN THE STREAM. */
function fakeSarvam() {
  const finals: number[][] = [];
  let cur: number[] = [];
  let silentMs = 0;
  return {
    finals,
    feed(b: ArrayBuffer) {
      const w = marker(b);
      if (w) { cur.push(w); silentMs = 0; return; }
      silentMs += 100;
      if (cur.length && silentMs >= 600) { finals.push(cur); cur = []; }
    },
    pending: () => cur.length,
  };
}

function run(audio: [number, number][], gated: boolean) {
  const gate = new SpeechGate();
  const stt = fakeSarvam();
  let sentMs = 0;
  for (const [rms, w] of audio) {
    const send = gated ? gate.push(chunk(w), rms) : [chunk(w)];
    for (const c of send) { stt.feed(c); sentMs += 100; }
  }
  return { finals: stt.finals, pending: stt.pending(), sentS: sentMs / 1000, capturedS: audio.length / 10, gate };
}

describe("SpeechGate (send only speech to STT)", () => {
  it("opens on speech with the pre-roll first, keeps short pauses, closes after the hangover with a silent tail", () => {
    const g = new SpeechGate({ preRollMs: 300, hangoverMs: 1000, tailMs: 300 });
    for (let i = 0; i < 20; i++) expect(g.push(chunk(), 0.002)).toEqual([]); // quiet room: nothing sent
    const pre = [chunk(91), chunk(92), chunk(93)];
    g.push(chunk(), 0.002);
    pre.forEach((c) => g.push(c, 0.003)); // quiet onset, still below threshold
    const start = g.push(chunk(1), 0.08);
    expect(start.map(marker)).toEqual([91, 92, 93, 1]); // the 300 ms before speech came first
    for (let i = 0; i < 5; i++) expect(g.push(chunk(), 0.002)).toHaveLength(1); // 500 ms pause: still streaming
    expect(g.isOpen).toBe(true);
    g.push(chunk(2), 0.08);
    let closing: ArrayBuffer[] = [];
    for (let i = 0; i < 10; i++) closing = g.push(chunk(), 0.002);
    expect(g.isOpen).toBe(false); // 1000 ms after the last speech
    expect(closing).toHaveLength(1 + 3); // last chunk + 300 ms of digital silence
    expect(closing.slice(1).every((c) => new Uint8Array(c).every((x) => x === 0))).toBe(true);
    expect(g.push(chunk(), 0.002)).toEqual([]);
  });

  it("adapts its threshold to background noise", () => {
    const g = new SpeechGate();
    for (let i = 0; i < 200; i++) g.push(chunk(), 0.02); // fan noise for 20 s
    expect(g.threshold).toBeGreaterThan(0.04);
    expect(g.isOpen).toBe(false);
    expect(g.push(chunk(), 0.021)).toEqual([]); // the fan alone does not open it
    expect(g.push(chunk(1), 0.09)).not.toEqual([]); // a voice over the fan does
  });

  it("starts with a low noise floor, so speech right at mic start is not taken as noise", () => {
    const g = new SpeechGate();
    expect(g.push(chunk(1), 0.08).map(marker)).toEqual([1]);
  });

  it("forgets the pre-roll when muted (JanVaani's own voice is never sent)", () => {
    const g = new SpeechGate();
    for (let i = 0; i < 5; i++) g.push(chunk(77), 0.004);
    g.mute();
    expect(g.push(chunk(1), 0.08).map(marker)).toEqual([1]);
  });

  it.each([
    ["quiet room", { noise: 0.002, speech: 0.06 }],
    ["fan / street noise", { noise: 0.02, speech: 0.09 }],
    ["soft speaker", { noise: 0.002, speech: 0.015 }],
  ])("%s: same utterances transcribed, far less audio sent", (_name, lv) => {
    const audio = interview({ ...lv, pauseS: 20, utterances: 12 });
    const off = run(audio, false);
    const on = run(audio, true);
    expect(on.finals).toEqual(off.finals); // every word, same segmentation, nothing clipped
    expect(on.pending).toBe(0); // no utterance left hanging without a final
    expect(on.finals.flat()).toHaveLength(12 * 9);
    expect(on.sentS).toBeLessThan(off.sentS * 0.3);
    expect(on.gate.capturedMs / 1000).toBe(off.capturedS);
  });
});
