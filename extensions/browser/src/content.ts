// Injected into the active tab when the toolbar icon is clicked (activeTab: no standing access to any site).
// Clicking the icon again hides or shows the mic. Speech -> server -> answers go straight into the page's controls,
// phrase by phrase while the person is still talking (live), or all at once at the end when live speech is unavailable.
// Live speech: each pause-cut piece of audio goes to JanVaani's server (Sarvam); if the server has no speech provider,
// the browser's own recognition is used instead.
import { discover, schema, signature, type Target } from "./discover";
import { add, apply, EMPTY, isAutocomplete, pickSuggestion, stateOf, summary, wordLimit, type Action, type Change, type Outcome } from "./fill";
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
    r.onerror = () => reject(r.error ?? new Error("FileReader failed"));
    r.readAsDataURL(blob);
  });
}

const MESSAGES: Record<string, string> = {
  login: "Please sign in to JanVaani in the tab that just opened.",
  server: "Can't reach the JanVaani server. Check your internet connection and try again.",
  rejected: "The JanVaani server couldn't read this page's form. Nothing was changed.",
  mic: "Microphone is blocked for this site.",
};

const words = (text: string) => text.split(/\s+/).filter(Boolean).length;
/** A box the person can put the cursor in and dictate into. */
const isBox = (el: Element | null): el is HTMLElement => el instanceof HTMLTextAreaElement ||
  el?.getAttribute("role") === "textbox" || (el instanceof HTMLInputElement && ["text", "search", ""].includes(el.type));
/** Dictation goes into multi-line boxes and question-like one-line boxes ("Will you require sponsorship...?"), never
 *  into a short field like "Full name", where a whole answer such as "my name is X, my email is Y" is meant to be split. */
const dictatable = (t: Target) => t.kind === "textarea" || (t.kind === "text" && (t.label.includes("?") || words(t.label) >= 8));
const clip = (text: string) => (text.length > 90 ? `…${text.slice(-90)}` : text);

/** A short glow on a control JanVaani just changed, so the person sees where their words went. */
function flash(el: HTMLElement) {
  el.animate?.([{ boxShadow: "0 0 0 3px rgba(37,99,235,.55)" }, { boxShadow: "0 0 0 3px rgba(37,99,235,0)" }],
    { duration: 1200, easing: "ease-out" });
}

interface Session {
  url: string;
  sig: string;
  targets: Target[];
  /** What every control held when we last looked or wrote it: anything that differs was edited by the person. */
  expected: Map<HTMLElement, string>;
  /** Live mode: work for each finished phrase runs in order, one at a time. */
  chain: Promise<void>;
  phrases: number;
  /** Does the server turn speech into text? Unknown until the first piece comes back. */
  serverStt?: boolean;
  /** Browser phrases held while that is still unknown, used only if the server can't. */
  held: string[];
  /** Pieces the server transcribed: live work happened, so stopping needs no second pass over the whole recording. */
  segments: number;
  previous: string;
  totals: Outcome;
  /** Dictation: the cursor was in this text box when the mic was tapped, so everything said goes straight into it. */
  box?: Target;
  /** The last box dictation wrote into (the person may have moved on to other fields since). */
  wrote?: Target;
  /** Where the box was before the last switch: the browser's phrase that was cut by the click goes there. */
  prevBox?: Target;
  error?: string;
}

class App {
  private widget = new Widget(() => void this.onMic(), () => this.hide());
  private recorder?: Recorder;
  private session?: Session;
  private history: Change[][] = []; // JanVaani's own changes on this page, one entry per phrase or recording, for "undo"
  private run = 0; // bumps on every start/hide, so a slow answer from an old run is ignored
  private lastBox?: HTMLElement; // the text box the cursor was in before the mic was tapped

  constructor() {
    document.documentElement.append(this.widget.host);
    // single-page apps change the URL without reloading: anything in flight belongs to the old page
    const left = () => { this.abandon(); this.history = []; };
    window.addEventListener("popstate", left);
    window.addEventListener("hashchange", left);
    // the box may already have the cursor when the toolbar icon is clicked (before this script was on the page)
    if (isBox(document.activeElement)) this.lastBox = document.activeElement;
    document.addEventListener("focusin", (e) => {
      const el = e.target as HTMLElement;
      if (el === this.widget.host || !e.isTrusted) return; // the mic tap, and our own filling, keep the box
      this.lastBox = isBox(el) ? el : undefined;
      if (this.widget.state === "recording" && this.session) this.follow(this.session, el);
    }, true);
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
    const run = ++this.run;
    const session: Session = { url: location.href, sig: signature(targets), targets,
      expected: new Map(targets.map((t) => [t.el, stateOf(t)])), chain: Promise.resolve(), phrases: 0, held: [],
      segments: 0, previous: "", totals: EMPTY,
      box: targets.find((t) => t.el === this.lastBox && dictatable(t)) };
    this.session = session;
    const { lang = "auto" } = await chrome.storage.local.get("lang");
    const rec = (this.recorder = new Recorder());
    rec.onLimit = () => void this.finish();
    const queue = (work: () => Promise<void>) => { session.chain = session.chain.then(work); };
    rec.onSegment = (wav) => {
      if (session.serverStt === false) return;
      // transcribe now, while the previous piece may still be filling; answers are still applied in order
      const heard = base64(wav).then((b) => send<{ transcript: string }>({ type: "transcribe", wav: b, lang }));
      const box = session.box;
      queue(() => this.segment(session, run, heard, lang, box));
    };
    rec.onPhrase = (text, beforeSplit) => {
      const box = beforeSplit ? session.prevBox : session.box;
      if (session.serverStt === undefined) session.held.push(text);
      else if (!session.serverStt) queue(() => this.phrase(session, run, text, lang, box));
    };
    try {
      await rec.start(lang);
    } catch {
      this.recorder = undefined;
      return this.widget.set("error", MESSAGES.mic);
    }
    this.widget.set("recording", session.box ? "Listening… writing into the box you selected. Tap again to stop."
      : `Listening… ${targets.length} questions found. Answers appear as you speak. Tap again to stop.`);
    this.widget.listen(() => rec.level());
  }

  /** While recording, clicking another field moves where the words go next: a question box gets what is said
   *  word for word, any other field returns to filling the whole form. No need to stop and start again. */
  private follow(s: Session, el: HTMLElement) {
    const t = discover(document).find((d) => d.el === el);
    if (!t) return; // a link, a button or our own widget: nothing changes
    const box = dictatable(t) ? t : undefined;
    if (box?.el === s.box?.el) return;
    if (box && !s.expected.has(box.el)) s.expected.set(box.el, stateOf(box));
    // the words said before this click belong to the old box: cut the speech here, before the box changes
    s.prevBox = s.box;
    this.recorder?.split();
    s.box = box;
    this.widget.say(box ? `Now writing into “${clip(box.label)}”. Keep talking.` : "Back to filling the whole form. Keep talking.", 0);
  }

  /** Live, server speech: one piece of audio (cut at a pause) -> text -> answers. */
  private async segment(s: Session, run: number, pending: Promise<Reply<{ transcript: string }>>, lang: string,
    box = s.box) {
    const heard = await pending;
    if (run !== this.run || s.serverStt === false) return;
    if (!heard.ok) {
      if (heard.error === "login") { this.abandon(); this.widget.set("error", MESSAGES.login); return; }
      if (heard.error !== "unavailable") return; // a passing failure: that piece is lost, keep going
      if (s.serverStt) this.recorder?.resumeBrowserSpeech(); // daily limit reached mid-recording
      s.serverStt = false; // no server speech (mock / no key / limit): the browser's phrases take over
      for (const text of s.held.splice(0)) await this.phrase(s, run, text, lang);
      return;
    }
    if (!s.serverStt) {
      s.serverStt = true;
      s.held = [];
      this.recorder?.stopBrowserSpeech();
    }
    s.segments++;
    const text = heard.data.transcript.trim();
    if (text && this.widget.state === "recording" && !box) this.widget.say(`Heard: “${clip(text)}”`, 0);
    if (text) await this.phrase(s, run, text, lang, box);
  }

  /** Live: one finished phrase -> its answers written into the page right away, as one undo step. */
  private async phrase(s: Session, run: number, text: string, lang: string, box = s.box) {
    if (run !== this.run || location.href !== s.url) return;
    s.phrases++;
    if (box) return this.dictate(s, text, box);
    const targets = discover(document); // fresh: fields the person or we filled since the last phrase now count as answered
    if (!targets.length) return;
    for (const t of targets) if (!s.expected.has(t.el)) s.expected.set(t.el, stateOf(t)); // a field that just appeared
    const context = s.previous;
    s.previous = text;
    const out = await send<{ results: Action[] }>({ type: "extract", fields: schema(targets), transcript: text, context, lang });
    if (run !== this.run || location.href !== s.url) return;
    if (!out.ok) {
      s.error = out.error;
      if (out.error === "login") { this.abandon(); this.widget.set("error", MESSAGES.login); }
      return;
    }
    const done = apply(targets.filter((t) => t.el.isConnected), out.data.results, this.history, s.expected);
    if (done.changes.length) this.history.push(done.changes);
    await this.settle(s, done);
    s.totals = add(s.totals, done);
    done.changes.forEach((c) => flash(c.target.el));
    const said = summary(done);
    if (said && this.widget.state === "recording") this.widget.say(`${said} Keep talking, or tap to stop.`, 0);
  }

  /** Autocomplete boxes keep only a value picked from their list: pick the suggestion that holds what was said. */
  private async settle(s: Session, done: Outcome) {
    for (const c of done.changes) {
      if (!isAutocomplete(c.target.el) || !(await pickSuggestion(c.target, c.after))) continue;
      c.after = stateOf(c.target); // "Pune" -> "Pune, Maharashtra, India": the page's own wording, kept for undo
      s.expected.set(c.target.el, c.after);
    }
  }

  /** Dictation: the words go straight into the selected box, added after what is there; no form matching. */
  private dictate(s: Session, text: string, box = s.box!) {
    if (!box.el.isConnected) return;
    s.wrote = box;
    s.expected.set(box.el, stateOf(box)); // the person's own typing in the box stays: we only add after it
    const done = apply([box], [{ op: "append", field_id: box.id, value: text }], this.history, s.expected);
    if (done.changes.length) this.history.push(done.changes);
    s.totals = add(s.totals, done);
    done.changes.forEach((c) => flash(c.target.el));
    const n = words(stateOf(box)), limit = wordLimit(box.label);
    const count = limit ? `${n} of ${limit} words${n > limit ? " (over the limit)" : ""}` : `${n} words`;
    if (this.widget.state === "recording") this.widget.say(`${count}. Keep talking, or tap to stop.`, 0);
  }

  private async finish() {
    const rec = this.recorder, s = this.session, run = this.run;
    if (!rec || !s) return;
    this.recorder = undefined;
    this.widget.set("processing", "Finishing up…");
    const { wav, browserText } = await rec.stop(); // the last phrase is queued before this resolves
    await s.chain;
    if (run !== this.run) return;
    if (s.wrote && !s.totals.populated && (s.phrases || s.segments)) return this.reportBox(run, s);
    if (s.phrases || s.segments) return this.report(run, s.totals, s.error);
    return this.batch(run, s, wav, browserText);
  }

  /** No live phrases (no speech heard live, or every piece failed): send the whole recording once, as before. */
  private async batch(run: number, s: Session, wav: Blob, browserText: string) {
    this.widget.set("processing", "Understanding your answers…");
    const { lang = "auto" } = await chrome.storage.local.get("lang");
    let transcript = "";
    const heard = await send<{ transcript: string }>({ type: "transcribe", wav: await base64(wav), lang });
    if (heard.ok) transcript = heard.data.transcript;
    else if (heard.error === "login") return this.fail(run, "login");
    if (!transcript) transcript = browserText; // no server speech (mock / no key / error): what the browser heard
    if (run !== this.run) return;
    if (!transcript.trim()) return this.fail(run, "", "I didn't catch any speech. Tap the mic and try again.");
    if (s.box) { this.dictate(s, transcript.trim()); return this.reportBox(run, s); }
    const out = await send<{ results: Action[] }>({ type: "extract", fields: schema(s.targets), transcript, lang });
    if (!out.ok) return this.fail(run, out.error);
    // stale result guard: same page, same form, nothing restarted while we waited
    if (run !== this.run || location.href !== s.url || signature(s.targets.filter((t) => t.el.isConnected)) !== s.sig) {
      return this.fail(run, "", "The page changed, so nothing was filled.", true);
    }
    const done = apply(s.targets, out.data.results, this.history, s.expected);
    if (done.changes.length) this.history.push(done.changes);
    await this.settle(s, done);
    done.changes.forEach((c) => flash(c.target.el));
    this.report(run, done);
  }

  private reportBox(run: number, s: Session) {
    if (run !== this.run) return;
    if (!s.totals.changes.length) return this.fail(run, s.error ?? "", s.error ? undefined : "Nothing was added to the box.");
    const box = s.wrote ?? s.box!;
    const n = words(stateOf(box)), limit = wordLimit(box.label);
    this.widget.set("success", `${n}${limit ? ` of ${limit}` : ""} words in the box. Please check before you submit.`);
  }

  private report(run: number, done: Outcome, error?: string) {
    const text = summary(done);
    if (!text) return error ? this.fail(run, error) : this.widget.set("error", "No answers matched this form. Nothing was changed.");
    if (!done.changes.length && !done.undone) return this.widget.set("error", text);
    this.widget.set("success", `${text} Please check before you submit.`);
  }

  private fail(run: number, code: string, text?: string, force = false) {
    if (run !== this.run && !force) return;
    this.widget.set("error", text ?? MESSAGES[code] ?? "Something went wrong. Nothing was changed.");
  }
}

const g = globalThis as unknown as { __janvaani?: App };
if (g.__janvaani) g.__janvaani.toggle();
else g.__janvaani = new App();
