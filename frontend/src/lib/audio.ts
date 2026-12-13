// Mic capture: AudioWorklet -> 16 kHz 16-bit mono PCM chunks (binary) + RMS level for noise/silence detection.
export interface MicHandle { stop(): void }
export interface MicCallbacks { onChunk(pcm: ArrayBuffer, rms: number): void; onLevel(rms: number): void }

export async function startMic(cb: MicCallbacks): Promise<MicHandle> {
  if (!navigator.mediaDevices?.getUserMedia) throw new Error("no-media-devices");
  // Mic needs HTTPS or localhost.
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
  });
  const ctx = new AudioContext();
  await ctx.audioWorklet.addModule("/pcm-worklet.js");
  const src = ctx.createMediaStreamSource(stream);
  const node = new AudioWorkletNode(ctx, "pcm-worklet");
  node.port.onmessage = (e: MessageEvent<{ pcm: ArrayBuffer; rms: number }>) => {
    cb.onLevel(e.data.rms);
    cb.onChunk(e.data.pcm, e.data.rms);
  };
  src.connect(node);
  return {
    stop() {
      node.port.onmessage = null;
      src.disconnect();
      stream.getTracks().forEach((t) => t.stop());
      void ctx.close();
    },
  };
}

// Energy-based voice activity: tells us speech start/end (Wispr commit), silence (5 s) and sustained noise.
export class LevelMonitor {
  private speaking = false;
  private lastVoice = performance.now();
  private quietSince = performance.now();
  private loudSince: number | null = null;
  constructor(
    private h: { onSpeechEnd(): void; onSilence(): void; onNoisy(): void },
    private speechThreshold = 0.02,
    private noiseThreshold = 0.08,
  ) {}
  private held = false;
  private answered = false; // something was heard since JanVaani last spoke: "could not hear" would be wrong
  reset() { this.speaking = false; this.answered = false; this.quietSince = performance.now(); this.loudSince = null; }
  /** The speech gate, the recogniser or the server heard the worker. This monitor's own level check is cruder
   *  (a quiet answer can stay under it), so their word wins until JanVaani speaks again. */
  heard() { this.answered = true; }
  /** While JanVaani itself is speaking, nothing counts: the 5 s answer window starts when it stops. */
  hold(on: boolean) { this.held = on; this.reset(); }
  feed(rms: number) {
    if (this.held) return;
    const now = performance.now();
    if (rms > this.speechThreshold) {
      this.speaking = true;
      this.lastVoice = now;
      this.quietSince = now;
    } else if (this.speaking && now - this.lastVoice > 800) {
      this.speaking = false;
      this.h.onSpeechEnd();
    }
    if (!this.speaking && !this.answered && now - this.quietSince > 5000) {
      this.quietSince = now;
      this.h.onSilence();
    }
    if (rms > this.noiseThreshold) {
      this.loudSince ??= now;
      if (now - this.loudSince > 6000) { this.loudSince = now; this.h.onNoisy(); }
    } else this.loudSince = null;
  }
}
