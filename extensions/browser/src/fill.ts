// Put verified answers straight into the page's own controls, the way a person typing or clicking would, and check
// that each control kept its value. Never submits: no form.submit(), no Enter key, no click on a submit button.
import type { Target } from "./discover";

export interface Result { field_id: string; value: string | boolean | string[] }

const norm = (s: string) => s.normalize("NFKC").replace(/\s+/g, " ").trim().toLowerCase();

function fire(el: HTMLElement, ...types: string[]) {
  for (const type of types) el.dispatchEvent(new Event(type, { bubbles: true, composed: true }));
}

/** React / Vue keep their own copy of value: go through the prototype setter so their change tracking sees it. */
function setNative(el: HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement, value: string) {
  const proto = Object.getPrototypeOf(el) as object;
  const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
  if (setter) setter.call(el, value); else el.value = value;
}

function typeInto(el: HTMLElement, value: string): boolean {
  fire(el, "focus", "focusin");
  if (el.getAttribute("role") === "textbox") {
    el.textContent = value;
    fire(el, "input");
  } else {
    setNative(el as HTMLInputElement, value);
    fire(el, "input", "change");
  }
  fire(el, "blur", "focusout");
  const now = el.getAttribute("role") === "textbox" ? el.textContent ?? "" : (el as HTMLInputElement).value;
  const digits = (s: string) => s.replace(/\D/g, "");
  return now === value || ((el as HTMLInputElement).type === "tel" && digits(now).endsWith(digits(value)));
}

function choose(el: HTMLSelectElement, value: string): boolean {
  const opt = Array.from(el.options).find((o) => norm(o.text) === norm(value) || norm(o.value) === norm(value));
  if (!opt) return false;
  fire(el, "focus", "focusin");
  setNative(el, opt.value);
  fire(el, "input", "change", "blur", "focusout");
  return el.selectedOptions[0] === opt;
}

const isChecked = (el: HTMLElement) => (el as HTMLInputElement).checked === true || el.getAttribute("aria-checked") === "true";

function tick(el: HTMLElement): boolean {
  if (!isChecked(el)) el.click(); // a real click: native inputs fire input/change, ARIA widgets run their handlers
  return isChecked(el);
}

function pick(t: Target, label: string): HTMLElement | undefined {
  for (const [text, el] of t.choices) if (norm(text) === norm(label)) return el;
  return undefined;
}

function empty(t: Target): boolean {
  if (t.kind === "radio" || t.kind === "checkbox_group" || t.kind === "checkbox") return ![...t.choices.values(), t.el].some(isChecked);
  if (t.kind === "select") { const s = t.el as HTMLSelectElement; return !(s.selectedIndex > 0 && s.value !== ""); }
  const v = t.el.getAttribute("role") === "textbox" ? t.el.textContent ?? "" : (t.el as HTMLInputElement).value;
  return !v.trim();
}

/** Returns how many controls verifiably took their answer. Answers for unknown ids or changed controls are skipped. */
export function apply(targets: Target[], results: Result[]): { filled: number; skipped: string[] } {
  const byId = new Map(targets.map((t) => [t.id, t]));
  let filled = 0;
  const skipped: string[] = [];
  for (const r of results) {
    const t = byId.get(r.field_id);
    // the person may have typed something meanwhile, or the control may be gone: leave it alone
    if (!t || !t.el.isConnected || !empty(t)) { skipped.push(r.field_id); continue; }
    let ok = false;
    if (t.kind === "checkbox") ok = r.value === true ? tick(t.el) : false; // "no" = leave it unticked
    else if (t.kind === "radio" && typeof r.value === "string") { const el = pick(t, r.value); ok = !!el && tick(el); }
    else if (t.kind === "checkbox_group" && Array.isArray(r.value)) {
      const els = r.value.map((v) => pick(t, v));
      ok = els.every(Boolean) && els.map((el) => tick(el!)).every(Boolean);
    } else if (t.kind === "select" && typeof r.value === "string") ok = choose(t.el as HTMLSelectElement, r.value);
    else if (typeof r.value === "string") ok = typeInto(t.el, r.value);
    if (ok) filled++; else skipped.push(r.field_id);
  }
  return { filled, skipped };
}
