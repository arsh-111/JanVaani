import { setTtsMode, speak, stopSpeaking } from "./speech";

/** Sarvam voice: audio is fetched first, then played. A skip must stop it, even mid-download. */
describe("speak (newest wins, skip silences)", () => {
  const played: string[] = [];
  let pending: { text: string; resolve: () => void }[] = [];
  beforeEach(() => {
    played.length = 0; pending = [];
    setTtsMode("sarvam");
    vi.stubGlobal("fetch", vi.fn((url: string, init: RequestInit) => new Promise((resolve, reject) => {
      const text = new URL(url, "http://x").searchParams.get("text")!;
      init.signal?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")));
      pending.push({ text, resolve: () => resolve({ ok: true, blob: async () => new Blob([text]) }) });
    })));
    URL.createObjectURL = vi.fn((b: Blob) => (b as unknown as { size: number }).size + "") as never;
    vi.stubGlobal("Audio", class {
      onended: (() => void) | null = null; onpause: (() => void) | null = null; onerror: (() => void) | null = null; src = "";
      constructor(src: string) { this.src = src; }
      play() { played.push(this.src); return Promise.resolve(); }
      pause() { this.onpause?.(); }
    });
  });
  afterEach(() => { vi.unstubAllGlobals(); setTtsMode("browser"); });

  it("a question skipped while its audio downloads is never played", async () => {
    const first = speak("question one", "mr");
    stopSpeaking(); // ASHA taps Skip
    await first; // resolves at once
    pending[0].resolve(); await new Promise((r) => setTimeout(r, 0));
    expect(played).toEqual([]);
  });

  it("a newer question replaces the one still loading", async () => {
    const first = speak("question one", "mr");
    const second = speak("question two!", "mr");
    await first;
    pending.forEach((p) => p.resolve()); await new Promise((r) => setTimeout(r, 0));
    expect(played).toEqual([String("question two!".length)]); // only the second one is heard
    stopSpeaking(); await second;
  });
});

/** Browser voice (Sarvam down): JanVaani must not count the question as finished while it is still being read. */
describe("speak (browser voice)", () => {
  let speaking = false;
  beforeEach(() => {
    vi.useFakeTimers();
    setTtsMode("browser");
    vi.stubGlobal("SpeechSynthesisUtterance", class { lang = ""; voice = null; onend: (() => void) | null = null; onerror: (() => void) | null = null; constructor(public text: string) {} });
    vi.stubGlobal("speechSynthesis", { get speaking() { return speaking; }, speak: () => { speaking = true; }, cancel: () => { speaking = false; }, getVoices: () => [] });
  });
  afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

  it("a slow voice is not cut short by a length estimate", async () => {
    let done = false;
    void speak("तुमचे वय किती आहे?", "mr").then(() => { done = true; });
    await vi.advanceTimersByTimeAsync(10000); // far longer than any estimate for 18 characters
    expect(done).toBe(false);                  // still being read out
    speaking = false;                          // the voice finished (no onend: some voices never send it)
    await vi.advanceTimersByTimeAsync(500);
    expect(done).toBe(true);
  });
});
