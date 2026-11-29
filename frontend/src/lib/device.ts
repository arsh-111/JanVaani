/// <reference types="vite/client" />
// Phone / field helpers: installable app (PWA), inline-PDF support and keeping the screen awake while recording.
import { useEffect, useState } from "react";

// ------------------------------------------------------------------ installable app
type InstallEvent = Event & { prompt(): Promise<void>; userChoice: Promise<{ outcome: string }> };
let deferred: InstallEvent | null = null;
const listeners = new Set<(v: boolean) => void>();
const announce = () => listeners.forEach((l) => l(!!deferred));

/** Register the service worker (production builds) and remember the browser's install offer. */
export function setupPwa(): void {
  if (typeof window === "undefined") return;
  window.addEventListener("beforeinstallprompt", (e) => { e.preventDefault(); deferred = e as InstallEvent; announce(); });
  window.addEventListener("appinstalled", () => { deferred = null; announce(); });
  if (!import.meta.env.PROD || !("serviceWorker" in navigator)) return;
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js").then(async () => {
      // also keep the scripts/styles/fonts this page already loaded, so the next start works without signal
      if (!("caches" in window)) return;
      const files = performance.getEntriesByType("resource").map((r) => r.name)
        .filter((u) => u.startsWith(location.origin + "/assets/"));
      const cache = await caches.open("JanVaani-shell-v1");
      await Promise.all(files.map(async (u) => { if (!(await cache.match(u))) await cache.add(u).catch(() => undefined); }));
    }).catch(() => undefined);
  });
}

/** True while the browser offers to install the app (Android Chrome / Edge; iOS uses Share → Add to Home Screen). */
export function useInstallable(): [boolean, () => Promise<void>] {
  const [can, setCan] = useState(!!deferred);
  useEffect(() => { listeners.add(setCan); return () => { listeners.delete(setCan); }; }, []);
  const install = async () => {
    if (!deferred) return;
    await deferred.prompt();
    await deferred.userChoice.catch(() => undefined);
    deferred = null;
    announce();
  };
  return [can, install];
}

// ------------------------------------------------------------------ PDF preview
/** Can this browser show a PDF inside the page? Android Chrome cannot (it only downloads), so phones get page
 *  images instead. `navigator.pdfViewerEnabled` is the standard signal; older browsers fall back to the UA. */
export function inlinePdfSupported(): boolean {
  if (typeof navigator === "undefined") return true;
  const v = (navigator as Navigator & { pdfViewerEnabled?: boolean }).pdfViewerEnabled;
  if (typeof v === "boolean") return v;
  return !/Android/i.test(navigator.userAgent);
}

// ------------------------------------------------------------------ screen wake lock
type Sentinel = { release(): Promise<void>; released?: boolean };
let lock: Sentinel | null = null;
let wanted = false;

/** Keep the screen on while the microphone is recording: a locked screen stops the mic in the browser. */
export async function keepAwake(on: boolean): Promise<void> {
  wanted = on;
  const wl = (navigator as Navigator & { wakeLock?: { request(type: "screen"): Promise<Sentinel> } }).wakeLock;
  if (!on) { const l = lock; lock = null; await l?.release().catch(() => undefined); return; }
  if (!wl || (lock && !lock.released) || document.visibilityState !== "visible") return;
  try { lock = await wl.request("screen"); } catch { lock = null; /* battery saver etc.: recording still works */ }
}

if (typeof document !== "undefined") {
  // the browser drops the lock when the app is hidden; take it again when the ASHA comes back
  document.addEventListener("visibilitychange", () => { if (wanted && document.visibilityState === "visible") void keepAwake(true); });
}
