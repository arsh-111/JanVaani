// Injected into the active tab when the toolbar icon is clicked (activeTab: no standing access to any site).
// Clicking the icon again hides or shows the mic. Speech -> server -> answers go straight into the page's controls.
import { discover, schema, signature, type Target } from "./discover";
import { apply, stateOf, summary, type Action, type Change } from "./fill";
import { Recorder } from "./recorder";
import { Widget } from "./widget";

type Reply<T> = { ok: true; data: T } | { ok: false; error: string };

async function send<T>(msg: object): Promise<Reply<T>> {
  try {
    return (await chrome.runtime.sendMessage(msg)) ?? { ok: false, error: "server" };
  } catch {
    return { ok: false, error: "server" }; // extension reloaded or worker gone: never leave the mic stuck
  }
}

function base64(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(String(r.result).split(",", 2)[1] ?? "");
    r.onerror = () => reject(r.error);
    r.readAsDataURL(blob);
  });
}

const MESSAGES: Record<string, string> = {
  login: "Please log in to JanVaani (the options page just opened).",
  server: "Can't reach the JanVaani server.",
  mic: "Microphone is blocked for this site.",
};

class App {
  private widget = new Widget(() => void this.onMic(), () => this.hide());
  private recorder?: Recorder;
  private snapshot?: { url: string; sig: string; targets: Target[]; states: Map<HTMLElement, string> };
  private history: Change[][] = []; // JanVaani's own changes on this page, one entry per recording, for "undo"
  private run = 0; // bumps on every start/hide, so a slow answer from an old run is ignored

  constructor() {
    document.documentElement.append(this.widget.host);
    // single-page apps change the URL without reloading: anything in flight belongs to the old page
    const left = () => { this.abandon(); this.history = []; };
    window.addEventListener("popstate", left);
    window.addEventListener("hashchange", left);
  }

  toggle() {
    if (this.widget.host.isConnected) this.hide();
    else document.documentElement.append(this.widget.host);
  }

  private hide() {
    this.abandon();
    this.widget.host.remove();
  }

  private abandon() {
    this.run++;
    this.recorder?.cancel();
    this.recorder = undefined;
    if (this.widget.state === "recording" || this.widget.state === "processing") this.widget.set("idle");
  }

  private async onMic() {
    if (this.widget.state === "recording") return this.finish();
    if (this.widget.state === "processing") return;
    const targets = discover(document);
    if (!targets.length) return this.widget.set("error", "No form fields found on this page.");
    // what every control holds now: later, anything that differs from this was edited by the person, not by us
    this.snapshot = { url: location.href, sig: signature(targets), targets,
      states: new Map(targets.map((t) => [t.el, stateOf(t)])) };
    const { lang = "auto" } = await chrome.storage.local.get("lang");
    this.recorder = new Recorder();
    this.recorder.onLimit = () => void this.finish();
    try {
      await this.recorder.start(lang);
    } catch {
      this.recorder = undefined;
      return this.widget.set("error", MESSAGES.mic);
    }
    this.widget.set("recording", `Listening… ${targets.length} questions found. Answer in any order, then tap again.`);
    const rec = this.recorder;
    this.widget.listen(() => rec.level());
  }

  private async finish() {
    const rec = this.recorder, snap = this.snapshot, run = ++this.run;
    if (!rec || !snap) return;
    this.recorder = undefined;
    this.widget.set("processing", "Understanding your answers…");
    const { lang = "auto" } = await chrome.storage.local.get("lang");
    const { wav, browserText } = await rec.stop();
    let transcript = "";
    const heard = await send<{ transcript: string }>({ type: "transcribe", wav: await base64(wav), lang });
    if (heard.ok) transcript = heard.data.transcript;
    else if (heard.error === "login") return this.fail(run, "login");
    if (!transcript) transcript = browserText; // no server speech (mock / no key / error): what the browser heard
    if (run !== this.run) return;
    if (!transcript.trim()) return this.fail(run, "", "I didn't catch any speech. Tap the mic and try again.");
    const out = await send<{ results: Action[] }>({ type: "extract", fields: schema(snap.targets), transcript, lang });
    if (!out.ok) return this.fail(run, out.error);
    // stale result guard: same page, same form, nothing restarted while we waited
    if (run !== this.run || location.href !== snap.url || signature(discoverSame(snap.targets)) !== snap.sig) {
      return this.fail(run, "", "The page changed, so nothing was filled.", true);
    }
    const done = apply(snap.targets, out.data.results, this.history, snap.states);
    if (done.changes.length) this.history.push(done.changes);
    const text = summary(done);
    if (!text) return this.widget.set("error", "No answers matched this form. Nothing was changed.");
    if (!done.changes.length && !done.undone) return this.widget.set("error", text);
    this.widget.set("success", `${text} Please check before you submit.`);
  }

  private fail(run: number, code: string, text?: string, force = false) {
    if (run !== this.run && !force) return;
    this.widget.set("error", text ?? MESSAGES[code] ?? "Something went wrong. Nothing was changed.");
  }
}

/** The snapshot's own targets, minus any whose element left the page (their signature then no longer matches). */
function discoverSame(targets: Target[]): Target[] {
  return targets.filter((t) => t.el.isConnected);
}

const g = globalThis as unknown as { __janvaani?: App };
if (g.__janvaani) g.__janvaani.toggle();
else g.__janvaani = new App();
