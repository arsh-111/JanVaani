// Apply the server's ordered actions straight to the page's own controls, the way a person typing or clicking would,
// and check each control kept its value. Never submits: no form.submit(), no Enter key, no click on a submit button.
//
// Every control's state is compared as a string. A change is only made if the control still holds what it held when
// recording started (or what JanVaani itself last wrote): an edit the person made meanwhile is never overwritten.
import { visible, type Target } from "./discover";

export type Op = "populate" | "correct" | "replace" | "append" | "clear" | "undo";
export interface Action { op: Op; field_id: string | null; value: string | boolean | string[] | null }
/** One control JanVaani changed: enough to undo it, and to see whether the person edited it since. */
export interface Change { target: Target; before: string; after: string }
export interface Outcome { populated: number; corrected: number; appended: number; cleared: number; undone: number;
  nothingToUndo: boolean; skipped: string[]; changes: Change[] }

const norm = (s: string) => s.normalize("NFKC").replace(/\s+/g, " ").trim().toLowerCase();
const isChecked = (el: HTMLElement) => (el as HTMLInputElement).checked === true || el.getAttribute("aria-checked") === "true";
const isTextbox = (el: HTMLElement) => el.getAttribute("role") === "textbox";

function fire(el: HTMLElement, ...types: string[]) {
  for (const type of types) el.dispatchEvent(new Event(type, { bubbles: true, composed: true }));
}

/** React / Vue keep their own copy of value: go through the prototype setter so their change tracking sees it. */
function setNative(el: HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el) as object, "value")?.set;
  if (setter) setter.call(el, value); else el.value = value;
}

/** The control's answer as a string: text, the chosen option's label, "true"/"false", or ticked labels one per line. */
export function stateOf(t: Target): string {
  if (t.kind === "radio" || t.kind === "checkbox_group") {
    return [...t.choices].filter(([, el]) => isChecked(el)).map(([label]) => label).join("\n");
  }
  if (t.kind === "checkbox") return String(isChecked(t.el));
  if (t.kind === "select") {
    const s = t.el as HTMLSelectElement;
    return s.selectedIndex > 0 && s.value !== "" ? norm(s.selectedOptions[0]?.text ?? "") : "";
  }
  return isTextbox(t.el) ? t.el.textContent ?? "" : (t.el as HTMLInputElement).value;
}

const blank = (t: Target, state: string) => (t.kind === "checkbox" ? state === "false" : state.trim() === "");

/** A "type, then pick from the list" box (Lever's location, many city / college fields). These pages wipe typed text
 *  that was not picked from their list when the box loses focus, so no blur is sent and a suggestion is picked. */
export function isAutocomplete(el: HTMLElement): boolean {
  if (!(el instanceof HTMLInputElement)) return false;
  if (el.getAttribute("role") === "combobox" || el.getAttribute("aria-autocomplete") || el.list) return true;
  return !!el.parentElement?.querySelector("[class*=dropdown], [role=listbox]");
}

function setText(el: HTMLElement, value: string) {
  fire(el, "focus", "focusin");
  if (isTextbox(el)) { el.textContent = value; fire(el, "input"); }
  else { setNative(el as HTMLInputElement, value); fire(el, "input", "change"); }
  if (!isAutocomplete(el)) fire(el, "blur", "focusout");
}

function suggestions(el: HTMLElement): HTMLElement[] {
  const ids = (el.getAttribute("aria-controls") || el.getAttribute("aria-owns") || "").split(/\s+/).filter(Boolean);
  const roots = [...ids.map((id) => el.ownerDocument.getElementById(id)), el.parentElement].filter((r): r is HTMLElement => !!r);
  return roots.flatMap((r) => Array.from(r.querySelectorAll<HTMLElement>(
    "[role=option], [class*=dropdown-location], [class*=suggestion], [class*=option]")))
    .filter((o) => o !== el && !!o.textContent?.trim() && visible(o));
}

/** After typing into an autocomplete box: let the page search (it may only search on a key press), then pick the
 *  suggestion that holds what was said ("Pune" -> "Pune, Maharashtra, India"). Nothing that does not hold it is picked. */
export async function pickSuggestion(t: Target, said: string, waitMs = 4000): Promise<boolean> {
  const el = t.el;
  const key = said.slice(-1) || "a";
  el.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true }));
  el.dispatchEvent(new KeyboardEvent("keyup", { key, bubbles: true }));
  const want = norm(said).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const first = new RegExp(`^${want}(?![\\p{L}\\p{M}\\p{N}])`, "u"); // "Pune" -> "Pune, Maharashtra", never "Punel"
  const inside = new RegExp(`(?<![\\p{L}\\p{M}\\p{N}])${want}(?![\\p{L}\\p{M}\\p{N}])`, "u");
  for (let waited = 0; waited <= waitMs; waited += 150) {
    const opts = suggestions(el).map((o) => [o, norm(o.textContent ?? "")] as const);
    const hit = (opts.find(([, t]) => first.test(t)) ?? opts.find(([, t]) => inside.test(t)))?.[0];
    if (hit) {
      for (const type of ["mousedown", "mouseup", "click"]) hit.dispatchEvent(new MouseEvent(type, { bubbles: true, cancelable: true }));
      return true;
    }
    await new Promise((r) => setTimeout(r, 150));
  }
  return false;
}

function toggle(el: HTMLElement, on: boolean) {
  if (isChecked(el) === on) return;
  if (on || !(el instanceof HTMLInputElement && el.type === "radio")) { el.click(); return; } // real clicks for widgets
  el.checked = false; // a native radio cannot be un-clicked: clear it and tell the page
  fire(el, "input", "change");
}

/** Put the control into `state` (as produced by stateOf). Returns false when the state is not possible here. */
function setState(t: Target, state: string): boolean {
  if (t.kind === "radio" || t.kind === "checkbox_group") {
    const want = new Set(state ? state.split("\n").map(norm) : []);
    const known = new Set([...t.choices.keys()].map(norm));
    if ([...want].some((w) => !known.has(w))) return false;
    for (const [label, el] of t.choices) if (!want.has(norm(label))) toggle(el, false);
    for (const [label, el] of t.choices) if (want.has(norm(label))) toggle(el, true);
    return true;
  }
  if (t.kind === "checkbox") { toggle(t.el, state === "true"); return true; }
  if (t.kind === "select") {
    const s = t.el as HTMLSelectElement;
    const opt = state === "" ? Array.from(s.options).find((o) => o.value === "")
      : Array.from(s.options).find((o) => norm(o.text) === norm(state) || norm(o.value) === norm(state));
    if (!opt) return false;
    fire(s, "focus", "focusin");
    setNative(s, opt.value);
    fire(s, "input", "change", "blur", "focusout");
    return true;
  }
  setText(t.el, state);
  return true;
}

function same(t: Target, now: string, want: string): boolean {
  if (t.kind === "radio" || t.kind === "checkbox_group") {
    return [...new Set(now.split("\n").map(norm))].sort().join("\n") === [...new Set(want.split("\n").map(norm))].sort().join("\n");
  }
  if (t.kind === "select") return norm(now) === norm(want);
  const digits = (s: string) => s.replace(/\D/g, "");
  return now === want || ((t.el as HTMLInputElement).type === "tel" && !!want && digits(now).endsWith(digits(want)));
}

/** The state an action asks for, from the state the control has now. */
function wanted(t: Target, a: Action, now: string): string | null {
  const v = a.value;
  if (a.op === "clear") return t.kind === "checkbox" ? "false" : "";
  if (t.kind === "checkbox") return typeof v === "boolean" ? String(v) : null;
  if (t.kind === "checkbox_group") {
    if (!Array.isArray(v)) return null;
    return (a.op === "append" ? [...(now ? now.split("\n") : []), ...v] : v).join("\n");
  }
  if (typeof v !== "string") return null;
  if (a.op === "append" && t.kind !== "radio" && t.kind !== "select") {
    const base = now.trimEnd();
    if (!base) return v;
    return base + (t.kind === "textarea" ? (/[.!?।]$/.test(base) ? " " : ". ") : ", ") + v;
  }
  return v;
}

/**
 * Apply actions in order. `history` holds earlier recordings' changes on this page (most recent last); "undo" pops one
 * and restores it, except where the person has edited a control since. `expected` (what each control should hold if
 * nobody else touched it: its value when recording started, or what JanVaani last wrote) is updated in place, so it
 * carries over from one live phrase to the next.
 */
export function apply(targets: Target[], actions: Action[], history: Change[][], expected: Map<HTMLElement, string>): Outcome {
  const byId = new Map(targets.map((t) => [t.id, t]));
  const out: Outcome = { populated: 0, corrected: 0, appended: 0, cleared: 0, undone: 0, nothingToUndo: false, skipped: [], changes: [] };

  for (const a of actions) {
    if (a.op === "undo") {
      const last = history.pop();
      if (!last) { out.nothingToUndo = true; continue; }
      for (const c of [...last].reverse()) {
        const now = stateOf(c.target);
        if (!c.target.el.isConnected || !same(c.target, now, c.after)) continue; // edited by hand since: keep it
        if (setState(c.target, c.before) && same(c.target, stateOf(c.target), c.before)) {
          out.undone++;
          expected.set(c.target.el, c.before);
        }
      }
      continue;
    }
    const t = a.field_id ? byId.get(a.field_id) : undefined;
    if (!t || !t.el.isConnected) { out.skipped.push(String(a.field_id)); continue; }
    const now = stateOf(t);
    const before = expected.has(t.el) ? expected.get(t.el)! : now;
    // the person typed or clicked here while JanVaani was listening or thinking: their edit wins
    if (!same(t, now, before) || (a.op === "populate" && !blank(t, now))) {
      out.skipped.push(t.id);
      continue;
    }
    const want = wanted(t, a, now);
    if (want === null || same(t, now, want)) { out.skipped.push(t.id); continue; }
    if (!setState(t, want) || !same(t, stateOf(t), want)) {
      setState(t, now); // the page refused (unknown option, input mask): put back what was there
      out.skipped.push(t.id);
      continue;
    }
    const after = stateOf(t);
    expected.set(t.el, after);
    const prior = out.changes.find((c) => c.target.el === t.el);
    if (prior) prior.after = after; else out.changes.push({ target: t, before: now, after });
    if (a.op === "populate") out.populated++;
    else if (a.op === "append") out.appended++;
    else if (a.op === "clear") out.cleared++;
    else out.corrected++;
  }
  return out;
}

/** "2 fields populated, 1 corrected": the only feedback, shown for a few seconds next to the mic. */
export function summary(o: Outcome): string | null {
  const parts: string[] = [];
  if (o.undone) parts.push(`Last change undone (${o.undone} field${o.undone === 1 ? "" : "s"})`);
  if (o.populated) parts.push(`${o.populated} field${o.populated === 1 ? "" : "s"} populated`);
  if (o.corrected) parts.push(`${o.corrected} corrected`);
  if (o.appended) parts.push(`${o.appended} added to`);
  if (o.cleared) parts.push(`${o.cleared} cleared`);
  if (!parts.length) return o.nothingToUndo ? "Nothing to undo yet." : null;
  return parts.join(", ") + ".";
}

/** Totals over a live session (one Outcome per phrase). */
export function add(a: Outcome, b: Outcome): Outcome {
  return { populated: a.populated + b.populated, corrected: a.corrected + b.corrected, appended: a.appended + b.appended,
    cleared: a.cleared + b.cleared, undone: a.undone + b.undone, nothingToUndo: a.nothingToUndo || b.nothingToUndo,
    skipped: [...a.skipped, ...b.skipped], changes: [...a.changes, ...b.changes] };
}

export const EMPTY: Outcome = { populated: 0, corrected: 0, appended: 0, cleared: 0, undone: 0, nothingToUndo: false,
  skipped: [], changes: [] };
/** "(up to 80 words)", "max 150 words", "within 120 words": an essay box's word limit, shown while dictating. */
export const wordLimit = (label: string): number | undefined =>
  Number(/(?:up to|max(?:imum)?|within|under|no more than|limit(?: of)?)\s*(?::\s*)?(\d+)\s*words/i.exec(label)?.[1]) || undefined;
