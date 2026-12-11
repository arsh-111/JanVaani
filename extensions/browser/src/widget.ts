// The only UI: a small floating mic (idle / recording / processing / success / error) and a short status line that
// fades out. Shadow DOM keeps page styles out and ours in. No answer list, no preview, no confirm step.

export type State = "idle" | "recording" | "processing" | "success" | "error";

const CSS = `
:host { all: initial; }
.wrap { position: fixed; right: 20px; bottom: 20px; z-index: 2147483647; display: flex; align-items: center; gap: 10px;
  font: 500 14px/1.35 "Noto Sans", "Noto Sans Devanagari", system-ui, sans-serif; flex-direction: row-reverse; }
.mic { width: 56px; height: 56px; border-radius: 50%; border: 0; cursor: pointer; display: grid; place-items: center;
  color: #fff; background: #1f5f8b; box-shadow: 0 6px 18px rgba(16, 42, 67, .28); transition: background .2s, transform .15s; }
.mic:hover { transform: scale(1.04); }
.mic:focus-visible { outline: 3px solid #f2b134; outline-offset: 3px; }
.mic svg { width: 26px; height: 26px; }
.recording .mic { box-shadow: 0 0 0 4px rgba(31, 95, 139, .22), 0 6px 18px rgba(16, 42, 67, .28); }
.wave { display: flex; align-items: center; gap: 1.5px; height: 28px; }
.wave i { display: block; width: 4px; height: 28px; border-radius: 2px; background: currentColor;
  transform: scaleY(.1); transition: transform 70ms linear; }
.processing .mic { background: #475569; cursor: progress; }
.success .mic { background: #2e7d4f; }
.error .mic { background: #9a3412; }
.spin { animation: spin 1s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }
.note { max-width: 260px; padding: 8px 12px; border-radius: 12px; background: #102a43; color: #fff;
  box-shadow: 0 6px 18px rgba(16, 42, 67, .25); opacity: 0; transform: translateY(4px); transition: opacity .25s, transform .25s; }
.note.show { opacity: 1; transform: none; }
.close { position: absolute; top: -6px; right: -6px; width: 20px; height: 20px; border-radius: 50%; border: 0;
  background: #fff; color: #102a43; font-size: 13px; line-height: 20px; cursor: pointer; box-shadow: 0 1px 4px rgba(0,0,0,.3); }
.micbox { position: relative; }
@media (prefers-reduced-motion: reduce) { .spin { animation: none; } .wave i { transition: none; } }
`;

const ICON: Record<State, string> = {
  idle: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/></svg>',
  recording: '<span class="wave" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i></span>',
  processing: '<svg class="spin" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"><path d="M12 3a9 9 0 1 0 9 9"/></svg>',
  success: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>',
  error: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"><path d="M12 7v6M12 17h.01"/><circle cx="12" cy="12" r="9.5"/></svg>',
};
const LABEL: Record<State, string> = {
  idle: "JanVaani: start speaking your answers", recording: "Stop and fill the form", processing: "Filling the form…",
  success: "Done", error: "Something went wrong",
};

const SHAPE = [0.55, 0.85, 1.15, 0.85, 0.55]; // centre bars rise most

export class Widget {
  readonly host: HTMLElement;
  private wrap: HTMLElement;
  private mic: HTMLButtonElement;
  private note: HTMLElement;
  private timer?: number;
  private smooth = 0;
  state: State = "idle";

  constructor(onMic: () => void, onClose: () => void) {
    this.host = document.createElement("div");
    this.host.setAttribute("data-janvaani", "");
    const root = this.host.attachShadow({ mode: "closed" });
    try {
      const sheet = new CSSStyleSheet();
      sheet.replaceSync(CSS); // constructed sheets are not blocked by a page's style-src CSP
      root.adoptedStyleSheets = [sheet];
    } catch {
      const style = document.createElement("style");
      style.textContent = CSS;
      root.append(style);
    }
    this.wrap = document.createElement("div");
    this.wrap.className = "wrap idle";
    const box = document.createElement("div");
    box.className = "micbox";
    this.mic = document.createElement("button");
    this.mic.className = "mic";
    this.mic.type = "button";
    this.mic.addEventListener("click", onMic);
    const close = document.createElement("button");
    close.className = "close";
    close.type = "button";
    close.textContent = "×";
    close.setAttribute("aria-label", "Hide JanVaani");
    close.addEventListener("click", onClose);
    this.note = document.createElement("div");
    this.note.className = "note";
    this.note.setAttribute("role", "status");
    this.note.setAttribute("aria-live", "polite");
    box.append(this.mic, close);
    this.wrap.append(box, this.note);
    root.append(this.wrap);
    this.set("idle");
  }

  set(state: State, message?: string) {
    this.state = state;
    this.wrap.className = `wrap ${state}`;
    this.mic.innerHTML = ICON[state]; // fixed markup from this file only, never page or server text
    this.mic.setAttribute("aria-label", LABEL[state]);
    this.mic.title = LABEL[state];
    this.mic.disabled = state === "processing";
    if (message !== undefined) this.say(message, state === "recording" ? 0 : 4000);
    if (state === "success" || state === "error") window.setTimeout(() => { if (this.state === state) this.set("idle"); }, 3000);
  }

  /** While recording, redraw the waveform every frame from the mic's loudness (0..1). Stops by itself on any other state. */
  listen(level: () => number) {
    const frame = (t: number) => {
      if (this.state !== "recording") return;
      this.draw(level(), t);
      requestAnimationFrame(frame);
    };
    this.smooth = 0;
    requestAnimationFrame(frame);
  }

  /** Silence: a flat line. Speech: centre bars rise most, each sways a little so the wave looks alive. */
  draw(level: number, t = 0) {
    // rise fast with the voice, fall back gently in pauses
    this.smooth = level > this.smooth ? level * 0.7 + this.smooth * 0.3 : level * 0.25 + this.smooth * 0.75;
    this.mic.querySelectorAll<HTMLElement>(".wave i").forEach((bar, i) => {
      const sway = 0.75 + 0.25 * Math.sin(t / 110 + i * 1.7);
      bar.style.transform = `scaleY(${(0.1 + 0.9 * Math.min(1, this.smooth * SHAPE[i] * sway)).toFixed(3)})`;
    });
  }

  say(message: string, hideAfterMs: number) {
    window.clearTimeout(this.timer);
    this.note.textContent = message; // textContent: never interpreted as HTML
    this.note.classList.add("show");
    if (hideAfterMs) this.timer = window.setTimeout(() => this.note.classList.remove("show"), hideAfterMs);
  }
}
