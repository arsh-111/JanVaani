// Pure reducer for the interview UI. Server WebSocket events drive every transition, so it is easy to unit test.

export type Speaker = "asha" | "family" | "filler" | "JanVaani";
export type Phase = "idle" | "connecting" | "listening" | "reask" | "manual" | "review" | "submitted" | "error";
/** manual = JanVaani listens to the ASHA <-> family conversation; auto = JanVaani asks each question aloud */
export type InterviewMode = "manual" | "auto";

export type L = "mr" | "hi" | "en";
export type ConvMode = "auto" | L;
export type Texts = Partial<Record<L, string>>;
export interface Option { value: string; label: string; labels?: Texts }
export interface QuestionEv {
  type: "question"; field_id: string; section: string; text: string; label: string; index: number | null;
  lang?: L; texts?: Texts; labels?: Texts;
  options: Option[]; field_type: string; reask: boolean;
  mode?: InterviewMode; source?: "JanVaani" | "asha" | "worker";
  /** auto mode: what JanVaani says aloud (natural lead-in + the question), per language */
  spoken?: Texts;
}
export interface ReaskEv {
  type: "reask"; field_id: string; kind: "reask" | "clarify" | "low_confidence"; code: string; message: string;
  question: string; text: string; attempt: number; max_attempts: number; options: Option[]; lang?: L; texts?: Texts;
  silent?: boolean;
}
export interface ManualEv {
  type: "manual_entry"; field_id: string; text: string; question: QuestionEv; lang?: L; texts?: Texts; silent?: boolean;
}
export interface FieldRef { field_id: string; section?: string; labels: Texts; texts?: Texts }
export interface AwaitingEv {
  type: "awaiting"; suggested: FieldRef | null; remaining: FieldRef[];
  sections?: { id: string; answered: number; total: number }[]; // per form section, for the grouped list
}
export interface UnrecognisedEv { type: "unrecognised_question"; transcript_id: number; text: string; candidates: FieldRef[] }
export interface Progress { answered: number; total: number; remaining: number; percent: number }
export interface Message {
  id: number; speaker: Speaker; text: string; final: boolean; confidence?: number; badge?: string;
  texts?: Texts; // same message in every language (JanVaani prompts, extracted values) -> shown in the screen language
  lang?: L | null; langTag?: string; mixed?: boolean; // detected language of a spoken utterance
  tid?: number; // transcript id (for "tap to fix speaker")
  askedField?: string | null; // ASHA utterance recognised as this CBAC question
  mappedTo?: string | null; // family utterance used as the answer to this question
  mappedFields?: string[]; // accepted fields in a multi-answer turn, in application order
  burst?: boolean;
  volunteered?: boolean;
  unmapped?: boolean;
  fieldLabels?: Texts; // ✓ value bubbles: which question it answered
}
export interface DoneEv {
  type: "done"; text: string; issues: Issue[]; answers: Record<string, unknown>;
  score: Score; flags: string[]; warnings: { field_id: string; message: string }[];
  pdf_already_updated?: boolean;
}
export interface Issue { field_id: string; code: string; message: string; detail?: string }
/** Score and referral actions, computed by the backend from the form definition. `enabled` is false for forms
 *  without scoring (no score card at all); `action_texts` carries each action's text per language. */
export interface Score {
  items: Record<string, number | null>; total: number; high_risk: boolean; actions: string[];
  enabled?: boolean; threshold?: number | null; action_texts?: Record<string, Partial<Record<L, string>>>;
}

export interface State {
  phase: Phase;
  recordId: string | null;
  mode: InterviewMode;
  question: QuestionEv | null; // the open question (asked by JanVaani in auto mode, by the ASHA in manual mode)
  awaiting: AwaitingEv | null; // manual mode: no open question, waiting for the ASHA
  hint: ReaskEv | ManualEv | null; // manual mode: silent problem for the ASHA (no modal, no TTS)
  unrecognised: UnrecognisedEv | null; // manual mode: ASHA asked something JanVaani could not place
  messages: Message[];
  partial: string | null;
  progress: Progress;
  reask: ReaskEv | null; // auto mode: modal + TTS
  manual: ManualEv | null;
  done: DoneEv | null;
  answers: Record<string, unknown>;
  lastIssue: Issue | null;
  pdfVersion: number;
  banners: { noise?: string; provider?: string; stt?: string; error?: string; warning?: string };
  sttActive: string | null;
  mock: boolean;
  speechActive: boolean;
  convMode: ConvMode; // what the ASHA chose: auto-detect or a fixed conversation language
  activeLang: L | null; // language JanVaani is currently asking / listening in
  lastSwitch: { from: L | null; to: L; at: number } | null;
}

export const initialState: State = {
  phase: "idle", recordId: null, mode: "manual", question: null, awaiting: null, hint: null, unrecognised: null,
  messages: [], partial: null,
  progress: { answered: 0, total: 0, remaining: 0, percent: 0 }, reask: null, manual: null, done: null,
  answers: {}, lastIssue: null, pdfVersion: 0, banners: {}, sttActive: null, mock: true, speechActive: false,
  convMode: "auto", activeLang: null, lastSwitch: null,
};

export type Action =
  | { type: "start"; recordId: string }
  | { type: "server"; event: any }
  | { type: "closeReask" }
  | { type: "closeManual" }
  | { type: "clearHint" }
  | { type: "dismissBanner"; key: keyof State["banners"] }
  | { type: "submitted" }
  | { type: "reviewOpen" }
  | { type: "reset" }
  | { type: "setConvMode"; mode: ConvMode }
  | { type: "setMode"; mode: InterviewMode }
  | { type: "relabel"; tid: number; speaker: "asha" | "family" };

let nextId = 1;
const push = (s: State, m: Omit<Message, "id">): Message[] => [...s.messages, { ...m, id: nextId++ }].slice(-150);
const keep = (s: State) => ({ mock: s.mock, convMode: s.convMode, mode: s.mode });

export function reducer(s: State, a: Action): State {
  switch (a.type) {
    case "start":
      return { ...initialState, ...keep(s), phase: "connecting", recordId: a.recordId };
    case "closeReask":
      return { ...s, reask: null, phase: s.phase === "reask" ? "listening" : s.phase };
    case "closeManual":
      return { ...s, manual: null, phase: s.phase === "manual" ? "listening" : s.phase };
    case "clearHint":
      return { ...s, hint: null, unrecognised: null };
    case "dismissBanner":
      return { ...s, banners: { ...s.banners, [a.key]: undefined } };
    case "submitted":
      return { ...s, phase: "submitted", reask: null, manual: null, hint: null, pdfVersion: s.pdfVersion + 1 };
    case "reviewOpen":
      return { ...s, phase: "review" };
    case "reset":
      return { ...initialState, ...keep(s) };
    case "setConvMode":
      return { ...s, convMode: a.mode, activeLang: a.mode === "auto" ? s.activeLang : a.mode };
    case "setMode":
      return { ...s, mode: a.mode };
    case "relabel": // optimistic: the server confirms with "relabeled"
      return { ...s, messages: s.messages.map((m) => (m.tid === a.tid ? { ...m, speaker: a.speaker } : m)) };
    case "server":
      return onEvent(s, a.event);
  }
}

function onEvent(s: State, ev: any): State {
  switch (ev.type) {
    case "language":
      return {
        ...s, activeLang: ev.active, convMode: ev.mode ?? s.convMode,
        lastSwitch: ev.switched ? { from: ev.previous ?? null, to: ev.active, at: Date.now() } : s.lastSwitch,
      };
    case "mode":
      return { ...s, mode: ev.mode };
    case "session":
      return { ...s, phase: "listening", sttActive: ev.stt?.active ?? null, mock: !!ev.mock };
    case "state":
      return { ...s, answers: ev.answers ?? s.answers };
    case "provider_warning":
      return { ...s, banners: { ...s.banners, provider: ev.message } };
    case "stt_error":
      return { ...s, banners: { ...s.banners, stt: ev.message }, sttActive: ev.fallback ?? s.sttActive };
    case "question": {
      const q = ev as QuestionEv;
      const changed = s.question?.field_id !== q.field_id;
      const reask = s.reask && s.reask.field_id !== q.field_id ? null : s.reask;
      // Only a question JanVaani itself asks (auto mode) appears as a JanVaani bubble. In manual mode the ASHA's own
      // words are already in the conversation; JanVaani just highlights which CBAC question it recognised.
      const spoken = (q.source ?? "JanVaani") === "JanVaani" && (changed || q.reask);
      return {
        ...s, question: q, reask, awaiting: null, unrecognised: null,
        hint: s.hint && s.hint.field_id !== q.field_id ? null : s.hint,
        manual: s.manual && s.manual.field_id !== q.field_id ? null : s.manual,
        phase: s.phase === "review" || s.phase === "submitted" ? s.phase : reask ? "reask" : "listening",
        messages: spoken ? push(s, { speaker: "JanVaani", text: q.text, texts: q.texts, lang: q.lang, final: true }) : s.messages,
      };
    }
    case "awaiting":
      return { ...s, question: null, awaiting: ev as AwaitingEv, hint: null };
    case "partial_transcript":
      return { ...s, partial: ev.text };
    case "final_transcript":
      return {
        ...s, partial: null,
        messages: push(s, {
          speaker: ev.speaker === "asha" || ev.speaker === "filler" ? ev.speaker : "family", text: ev.text, final: true,
          confidence: ev.confidence, lang: ev.lang ?? null, langTag: ev.lang_tag, mixed: !!ev.mixed, tid: ev.transcript_id,
          askedField: ev.asked_field ?? null, mappedTo: ev.mapped_to ?? null, volunteered: !!ev.volunteered,
          mappedFields: Array.isArray(ev.mapped_fields) ? ev.mapped_fields : undefined,
          burst: ev.burst === true ? true : undefined,
        }),
      };
    case "relabeled":
      return { ...s, messages: s.messages.map((m) => (m.tid === ev.transcript_id ? { ...m, speaker: ev.speaker } : m)) };
    case "unmapped":
      return { ...s, messages: s.messages.map((m) => (m.tid === ev.transcript_id ? { ...m, unmapped: true } : m)) };
    case "unrecognised_question":
      return { ...s, unrecognised: ev as UnrecognisedEv };
    case "speech_start":
      return { ...s, speechActive: true };
    case "speech_end":
      return { ...s, speechActive: false };
    case "answer_extracted": {
      const closes = s.reask?.field_id === ev.field_id;
      const closesManual = s.manual?.field_id === ev.field_id;
      const answers: State["answers"] = { ...s.answers, ...ev.derived_answers, [ev.field_id]: ev.value };
      for (const fieldId of ev.cleared_fields ?? []) delete answers[fieldId];
      return {
        ...s,
        answers,
        reask: closes ? null : s.reask,
        manual: closesManual ? null : s.manual,
        hint: s.hint?.field_id === ev.field_id ? null : s.hint,
        phase: closes || closesManual ? "listening" : s.phase,
        lastIssue: null,
        banners: { ...s.banners, noise: undefined, warning: ev.warnings?.[0]?.message ?? s.banners.warning },
        messages: push(s, {
          speaker: "JanVaani", text: `✓ ${ev.display || "—"}`, final: true, confidence: ev.confidence, badge: ev.badge,
          texts: ev.displays ? Object.fromEntries(Object.entries(ev.displays).map(([k, v]) => [k, `✓ ${v || "—"}`])) : undefined,
          fieldLabels: ev.labels, mappedTo: ev.field_id,
        }),
      };
    }
    case "answer_refined": {
      // A free-text answer cleaned by the AI a moment later ("I live in Shivapur…" -> "Shivapur"): update the value
      // and the line already shown for it, instead of adding a new one.
      const idx = s.messages.map((m) => m.speaker === "JanVaani" ? m.mappedTo : undefined).lastIndexOf(ev.field_id);
      const tick = (v: string) => `✓ ${v || "—"}`;
      const messages = idx < 0 ? s.messages : s.messages.map((m, i) => i !== idx ? m : {
        ...m, text: tick(ev.display), confidence: ev.confidence, badge: ev.badge,
        texts: ev.displays ? Object.fromEntries(Object.entries(ev.displays).map(([k, v]) => [k, tick(v as string)])) : m.texts,
      });
      return { ...s, answers: { ...s.answers, [ev.field_id]: ev.value }, messages };
    }
    case "validation_failed":
      return { ...s, lastIssue: ev.issues?.[0] ?? null };
    case "reask":
      if (ev.silent) return { ...s, hint: ev as ReaskEv }; // manual mode: quiet hint, the conversation continues
      return {
        ...s, reask: ev as ReaskEv, phase: "reask",
        messages: push(s, { speaker: "JanVaani", text: ev.text, texts: ev.texts, lang: ev.lang, final: true }),
      };
    case "manual_entry":
      if (ev.silent) return { ...s, hint: ev as ManualEv };
      return { ...s, manual: ev as ManualEv, reask: null, phase: "manual" };
    case "noise":
      return { ...s, banners: { ...s.banners, noise: ev.text } };
    case "progress":
      return { ...s, progress: { answered: ev.answered, total: ev.total, remaining: ev.remaining, percent: ev.percent } };
    case "pdf_updated":
      return { ...s, pdfVersion: s.pdfVersion + 1 };
    case "resumed": // Resume after Stop / review: back to the interview; the next question follows
      return { ...s, phase: "listening", done: null, reask: null, manual: null, hint: null, unrecognised: null };
    case "done":
      return {
        ...s, done: ev as DoneEv, phase: "review", reask: null, manual: null, hint: null, awaiting: null, answers: ev.answers,
        pdfVersion: s.pdfVersion + (ev.pdf_already_updated === true ? 0 : 1),
        messages: push(s, { speaker: "JanVaani", text: ev.text, texts: ev.texts, final: true }),
      };
    case "error":
      return { ...s, banners: { ...s.banners, error: ev.message } };
    default:
      return s;
  }
}

export function progressText(p: Progress, template: string): string {
  return template
    .replace("{answered}", String(p.answered))
    .replace("{total}", String(p.total))
    .replace("{remaining}", String(p.remaining));
}

export function badgeFor(conf: number | null | undefined): "green" | "amber" | "red" | "none" {
  if (conf == null) return "none";
  if (conf >= 0.8) return "green";
  if (conf >= 0.6) return "amber";
  return "red";
}
