// Find the visible, editable, non-sensitive form controls on a page, the question each one asks and whether it is
// already answered (answered controls only change on a spoken correction; their values never leave the page).
// Page text is untrusted: it only ever becomes a label string sent as data, never code or HTML.

export type Kind = "text" | "textarea" | "email" | "tel" | "number" | "date" | "url" | "select" | "radio" | "checkbox"
  | "checkbox_group";

export interface Target {
  id: string;
  kind: Kind;
  label: string;
  options: string[];
  required: boolean;
  min?: number;
  max?: number;
  maxlength?: number;
  filled: boolean; // already answered when recording started (the value itself never leaves the page)
  el: HTMLElement; // the control (text-like, select, single checkbox) or the group container
  choices: Map<string, HTMLElement>; // option label -> radio / checkbox element
}

/** The server's limits for one field's choices (webform.WebField): a longer list is cut, never refused. */
export const MAX_OPTIONS = 1000, MAX_OPTION_CHARS = 200;

/** What goes to the server: no element, no attribute, no page URL. */
export function schema(targets: Target[]) {
  return targets.map(({ id, kind, label, options, required, min, max, maxlength, filled }) => ({
    id, type: kind, label, options: options.slice(0, MAX_OPTIONS).map((o) => o.slice(0, MAX_OPTION_CHARS)), required,
    ...(min !== undefined ? { min } : {}), ...(max !== undefined ? { max } : {}), ...(maxlength ? { maxlength } : {}),
    ...(filled ? { filled } : {}),
  }));
}

/** Changes when the form on the page changes, so results for one form never land in another. */
export function signature(targets: Target[]): string {
  return targets.map((t) => `${t.id}:${t.kind}:${t.label}:${t.options.join("|")}`).join("\n");
}

const TEXT_TYPES: Record<string, Kind> = { "": "text", text: "text", email: "email", tel: "tel", number: "number",
  date: "date", url: "url" };
const SENSITIVE = /pass(word|code|phrase)|\botp\b|one.?time|verification.?code|security.?code|\bcvv|\bcvc|card.?(number|no)|credit.?card|debit.?card|expir|captcha|\bssn\b|social.?security|aadha?ar|\bpan\b.?(no|number|card)?|\biban\b|routing|account.?(number|no)|\bpin\b|secret|token/i;
const SENSITIVE_AUTOCOMPLETE = /^(cc-|one-time-code|current-password|new-password)/;
const MAX_FIELDS = 80;

// After whitespace is collapsed, any whitespace run is a single space, so the trailing markers are
// stripped with plain string checks instead of backtracking regular expressions.
const dropSpace = (s: string) => (s.endsWith(" ") ? s.slice(0, -1) : s);

function stripRequired(s: string): string {
  const t = dropSpace(s);
  return t.slice(-10).toLowerCase() === "(required)" ? dropSpace(t.slice(0, -10)) : s;
}

function stripStars(s: string): string {
  const t = dropSpace(s);
  let end = t.length;
  while (end > 0 && (t[end - 1] === "*" || t[end - 1] === "✱")) end--;
  return end < t.length ? dropSpace(t.slice(0, end)) : s;
}

const clean = (s: string | null | undefined) =>
  stripStars(stripRequired((s ?? "").replace(/\s+/g, " "))).trim().slice(0, 300);

function textOf(el: Element | null): string {
  if (!el) return "";
  // innerText skips hidden helper text where layout exists; jsdom has no layout, so textContent is the fallback
  const t = (el as HTMLElement).innerText;
  return clean(typeof t === "string" && t.trim() ? t : el.textContent);
}

export function visible(el: Element): boolean {
  const he = el as HTMLElement & { checkVisibility?: (o?: object) => boolean };
  if (typeof he.checkVisibility === "function" && !he.checkVisibility({ visibilityProperty: true, opacityProperty: false })) {
    return false;
  }
  for (let n: Element | null = el; n; n = n.parentElement) {
    if ((n as HTMLElement).hidden || n.getAttribute("aria-hidden") === "true") return false;
    const s = getComputedStyle(n);
    if (s.display === "none" || s.visibility === "hidden") return false;
  }
  return true;
}

function disabled(el: Element): boolean {
  return (el as HTMLInputElement).disabled || (el as HTMLInputElement).readOnly
    || el.getAttribute("aria-disabled") === "true" || el.getAttribute("aria-readonly") === "true"
    || !!el.closest("fieldset[disabled], [inert]");
}

function byIds(doc: Document, ids: string | null): string {
  return clean((ids ?? "").split(/\s+/).map((id) => (id ? textOf(doc.getElementById(id)) : "")).join(" "));
}

/** The control's own name: aria-labelledby, aria-label, <label for>, wrapping <label>, then hints. */
function ownLabel(el: HTMLElement): string {
  const doc = el.ownerDocument;
  const named = byIds(doc, el.getAttribute("aria-labelledby")) || clean(el.getAttribute("aria-label"));
  if (named) return named;
  const labels = (el as HTMLInputElement).labels;
  if (labels && labels.length) return clean(Array.from(labels).map(textOf).join(" "));
  return "";
}

const HEADING = "legend, [role=heading], label, h1, h2, h3, h4, h5, h6, [data-automation-id=formLabel], .label, .question, " +
  "[class*=application-label], [class*=question-title], [class*=questionTitle], [class*=field-label], [class*=fieldLabel]";

/** The question around a control or group: the nearest heading / legend / label above it in a small container. */
function containerLabel(el: HTMLElement, controls: Set<Element>): string {
  let node: HTMLElement | null = el.parentElement;
  for (let depth = 0; node && depth < 6; depth++, node = node.parentElement) {
    const group = byIds(node.ownerDocument, node.getAttribute("aria-labelledby")) ||
      (node.matches("[role=radiogroup], [role=group], fieldset, [role=listitem]") ? clean(node.getAttribute("aria-label")) : "");
    if (group) return group;
    let nearest = "";
    for (const h of Array.from(node.querySelectorAll(HEADING))) {
      const before = h.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING;
      const ownsControl = Array.from(controls).some((c) => h.contains(c));
      const forOther = h instanceof HTMLLabelElement && h.htmlFor && h.htmlFor !== el.id;
      if (before && !ownsControl && !forOther && textOf(h)) nearest = textOf(h);
    }
    if (nearest) return nearest;
  }
  return "";
}

function hint(el: HTMLElement): string {
  const name = (el.getAttribute("name") ?? "").replace(/[_\-[\]]+/g, " ").replace(/([a-z])([A-Z])/g, "$1 $2");
  return clean(el.getAttribute("placeholder") || el.getAttribute("title") || name);
}

function sensitive(el: HTMLElement, label: string): boolean {
  const ac = (el.getAttribute("autocomplete") ?? "").toLowerCase();
  if (SENSITIVE_AUTOCOMPLETE.test(ac) || (el as HTMLInputElement).type === "password") return true;
  const words = [label, el.getAttribute("name"), el.id, el.getAttribute("placeholder"), el.getAttribute("aria-label")].join(" ");
  return SENSITIVE.test(words) || !!el.closest("[class*=captcha], [id*=captcha], .g-recaptcha, .h-captcha");
}

function checked(el: Element): boolean {
  return (el as HTMLInputElement).checked === true || el.getAttribute("aria-checked") === "true";
}

function optionLabel(el: HTMLElement): string {
  return ownLabel(el) || clean(el.getAttribute("data-value")) || textOf(el) || clean((el as HTMLInputElement).value);
}

function num(v: string | null): number | undefined {
  return v !== null && v !== "" && Number.isFinite(Number(v)) ? Number(v) : undefined;
}

export function discover(doc: Document = document): Target[] {
  const all = Array.from(doc.querySelectorAll<HTMLElement>(
    "input, textarea, select, [role=radio], [role=checkbox], [role=textbox][contenteditable=true]"));
  const usable = all.filter((el) => visible(el) && !disabled(el) && !el.closest("[data-janvaani]"));
  const controls = new Set<Element>(usable);
  const out: Target[] = [];
  const add = (t: Omit<Target, "id">) => { if (out.length < MAX_FIELDS) out.push({ ...t, id: `f${out.length}` }); };
  const label = (el: HTMLElement) => ownLabel(el) || containerLabel(el, controls) || hint(el);
  const required = (el: HTMLElement, text: string) =>
    (el as HTMLInputElement).required || el.getAttribute("aria-required") === "true" || /\*\s*$/.test(text);

  // Radios and checkboxes become groups: native by name, ARIA (Google Forms) by their group / question container.
  const groups = new Map<Element | string, HTMLElement[]>();
  const groupKey = (el: HTMLElement) => {
    const name = el.getAttribute("name");
    if (el instanceof HTMLInputElement && name) return `${el.type}:${name}`;
    return el.closest("[role=radiogroup], [role=group], fieldset, [role=listitem], [role=list]") ?? el;
  };

  for (const el of usable) {
    const role = el.getAttribute("role");
    const type = el instanceof HTMLInputElement ? el.type.toLowerCase() : "";
    if (type === "radio" || type === "checkbox" || role === "radio" || role === "checkbox") {
      const key = groupKey(el);
      groups.set(key, [...(groups.get(key) ?? []), el]);
      continue;
    }
    let kind: Kind | undefined;
    if (el instanceof HTMLTextAreaElement || role === "textbox") kind = "textarea";
    else if (el instanceof HTMLSelectElement) kind = el.multiple ? undefined : "select";
    else if (el instanceof HTMLInputElement) kind = TEXT_TYPES[type];
    if (!kind) continue;
    const text = label(el);
    if (!text || sensitive(el, text)) continue;
    const value = el.getAttribute("role") === "textbox" ? el.textContent ?? "" : (el as HTMLInputElement).value;
    if (kind === "select") {
      const sel = el as HTMLSelectElement;
      const opts = Array.from(sel.options).filter((o) => !o.disabled && o.value !== "" && clean(o.text));
      if (!opts.length) continue;
      add({ kind, label: text, options: opts.map((o) => clean(o.text)), required: required(el, text), el, choices: new Map(),
        filled: sel.selectedIndex > 0 && sel.value !== "" });
      continue;
    }
    const input = el as HTMLInputElement;
    add({ kind, label: text, options: [], required: required(el, text), el, choices: new Map(), filled: !!value.trim(),
      min: num(el.getAttribute("min")), max: num(el.getAttribute("max")),
      maxlength: input.maxLength > 0 ? input.maxLength : undefined });
  }

  for (const [key, els] of groups) {
    const filled = els.some(checked); // answered fields are kept unless the person clearly asks to change them
    const first = els[0];
    const isRadio = (first as HTMLInputElement).type === "radio" || first.getAttribute("role") === "radio";
    const container = typeof key === "string" ? (first.closest("fieldset, [role=radiogroup], [role=group]") as HTMLElement ?? first) : key as HTMLElement;
    const choices = new Map<string, HTMLElement>();
    for (const el of els) { const t = optionLabel(el); if (t && !choices.has(t)) choices.set(t, el); }
    if (!isRadio && els.length === 1) {
      const text = optionLabel(first) || label(first);
      if (text && !sensitive(first, text)) {
        add({ kind: "checkbox", label: text, options: [], required: required(first, text), el: first, choices, filled });
      }
      continue;
    }
    const text = (container !== first ? containerLabel(els[0], controls) || ownLabel(container) : "") || label(first);
    if (!text || choices.size < 2 || sensitive(first, text)) continue;
    add({ kind: isRadio ? "radio" : "checkbox_group", label: text, options: [...choices.keys()],
      required: els.some((e) => required(e, text)), el: container, choices, filled });
  }
  return out;
}
