// Browser speech: Web Speech API recognition (keyless "real" fallback, Chrome) and speechSynthesis TTS.
import { auth } from "./api";
import { bcp47, type Lang } from "./i18n";

type Rec = any;

export function browserSttSupported(): boolean {
  return typeof window !== "undefined" && !!((window as any).SpeechRecognition || (window as any).webkitSpeechRecognition);
}

export function startBrowserStt(lang: Lang, onResult: (text: string, final: boolean, confidence: number) => void,
  onError: (err: string) => void): { stop(): void; pause(p: boolean): void } {
  const Ctor = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
  const rec: Rec = new Ctor();
  rec.lang = bcp47(lang);
  rec.continuous = true;
  rec.interimResults = true;
  let stopped = false;
  let paused = false;
  rec.onresult = (e: any) => {
    for (let i = e.resultIndex; i < e.results.length; i++) {
      const r = e.results[i];
      onResult(r[0].transcript, r.isFinal, r[0].confidence ?? 0);
    }
  };
  rec.onerror = (e: any) => { if (e.error !== "no-speech" && e.error !== "aborted") onError(e.error); };
  rec.onend = () => { if (!stopped && !paused) { try { rec.start(); } catch { /* already started */ } } };
  rec.start();
  return {
    stop() { stopped = true; rec.stop(); },
    pause(p: boolean) {
      paused = p;
      try { if (p) rec.stop(); else rec.start(); } catch { /* ignore state errors */ }
    },
  };
}

let ttsMode: "browser" | "sarvam" = "browser";
export const setTtsMode = (m: "browser" | "sarvam") => { ttsMode = m; };

// Only one thing is spoken at a time, and the newest request wins: a skipped question must never be read out
// after the skip (its audio may still be downloading), and two questions must never overlap.
let current: { abort: AbortController; audio?: HTMLAudioElement; done: () => void } | null = null;

/** Stop whatever is being spoken (or still being fetched) right now. */
export function stopSpeaking(): void {
  const c = current;
  current = null;
  if (c) {
    c.abort.abort();
    if (c.audio) { c.audio.pause(); c.audio.src = ""; }
    c.done();
  }
  if (typeof speechSynthesis !== "undefined") speechSynthesis.cancel();
}

let speechRecord: string | null = null;
/** The interview being spoken: its own form decides which question audio the server may cache. */
export function setSpeechRecord(id: string | null) { speechRecord = id; }

/** Speak text; resolves when finished, or as soon as it is stopped or replaced by a newer request. */
export async function speak(text: string, lang: Lang): Promise<void> {
  stopSpeaking();
  let done!: () => void;
  const finished = new Promise<void>((res) => { done = res; });
  const me = { abort: new AbortController(), done, audio: undefined as HTMLAudioElement | undefined };
  current = me;
  const live = () => current === me;
  void play(text, lang, me, live).finally(() => { if (live()) current = null; done(); });
  return finished;
}

async function play(text: string, lang: Lang, me: { abort: AbortController; audio?: HTMLAudioElement }, live: () => boolean): Promise<void> {
  if (ttsMode === "sarvam") {
    try {
      const rec = speechRecord ? `&record_id=${encodeURIComponent(speechRecord)}` : "";
      const r = await fetch(`/api/tts?lang=${lang}&text=${encodeURIComponent(text)}${rec}`, {
        signal: me.abort.signal, headers: auth.token ? { Authorization: `Bearer ${auth.token}` } : {}, // login required
      });
      if (r.ok) {
        const blob = await r.blob();
        if (!live()) return; // skipped / replaced while downloading: never play it
        const audio = new Audio(URL.createObjectURL(blob));
        me.audio = audio;
        await new Promise<void>((res) => {
          audio.onended = () => res(); audio.onerror = () => res(); audio.onpause = () => res();
          void audio.play().catch(() => res());
        });
        return;
      }
    } catch { if (!live()) return; /* otherwise fall back to the browser voice */ }
  }
  if (typeof speechSynthesis === "undefined" || !live()) return;
  const u = new SpeechSynthesisUtterance(text);
  u.lang = bcp47(lang);
  const voice = speechSynthesis.getVoices().find((v) => v.lang === u.lang) ||
    speechSynthesis.getVoices().find((v) => v.lang.startsWith(lang));
  if (voice) u.voice = voice;
  // Finished when the voice says so, or when it is no longer speaking (some voices never send onend). A guess from
  // the text length cut slow voices short: the mic reopened, and "could not hear" came mid-question.
  await new Promise<void>((res) => {
    const started = Date.now();
    const finish = () => { clearInterval(poll); res(); };
    const poll = setInterval(() => {
      const gone = !speechSynthesis.speaking && Date.now() - started > 1500; // it may take a moment to start
      if (gone || !live() || Date.now() - started > 60000) finish(); // never hang the loop
    }, 250);
    u.onend = finish;
    u.onerror = finish;
    speechSynthesis.speak(u);
  });
}
