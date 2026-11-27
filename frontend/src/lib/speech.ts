// Browser speech: Web Speech API recognition (keyless "real" fallback, Chrome) and speechSynthesis TTS.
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

/** Speak text; resolves when finished (or immediately if no voice is available). */
export async function speak(text: string, lang: Lang): Promise<void> {
  if (ttsMode === "sarvam") {
    try {
      const r = await fetch(`/api/tts?lang=${lang}&text=${encodeURIComponent(text)}`);
      if (r.ok) {
        const audio = new Audio(URL.createObjectURL(await r.blob()));
        await new Promise<void>((res) => { audio.onended = () => res(); audio.onerror = () => res(); void audio.play().catch(() => res()); });
        return;
      }
    } catch { /* fall back to browser voice */ }
  }
  if (typeof speechSynthesis === "undefined") return;
  speechSynthesis.cancel();
  const u = new SpeechSynthesisUtterance(text);
  u.lang = bcp47(lang);
  const voice = speechSynthesis.getVoices().find((v) => v.lang === u.lang) ||
    speechSynthesis.getVoices().find((v) => v.lang.startsWith(lang));
  if (voice) u.voice = voice;
  await new Promise<void>((res) => {
    u.onend = () => res();
    u.onerror = () => res();
    speechSynthesis.speak(u);
    setTimeout(res, Math.min(15000, 1500 + text.length * 90)); // never hang the loop
  });
}
