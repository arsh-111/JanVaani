import { useState } from "react";
import { api, ApiError } from "../lib/api";
import { t, type Key, type Lang } from "../lib/i18n";
import { PdfLinks, type FormInfo, type Question } from "./FormLibrary";
import { PdfMarker } from "./PdfMarker";
import { StandardsMap } from "./StandardsMap";

type Texts = Partial<Record<Lang, string>>;
type Step = "review" | "translate" | "standards" | "publish";
type Translation = { from_memory: number; machine: number; remaining: number; model_installed: boolean };
const LANG_ORDER: Lang[] = ["en", "mr", "hi"];
const LANG_KEY: Record<Lang, Key> = { en: "langEn", mr: "langMr", hi: "langHi" };
/** Free-answer types a supervisor may switch between (choice / yes-no / scored questions keep the PDF's type). */
const FREE_TYPES = ["text", "int", "number", "date", "phone", "pincode", "email", "identifier", "abha_number", "abha_address", "lgd_code", "hfr_id"];
const ADD_TYPES = [...FREE_TYPES, "yesno", "choice", "multi"];
const KINDS = ["person_name", "place", "facility", "address", "text"];
/** The interviewer's profile details a question can be filled from (backend forms.PROFILE_KEYS). */
export const PROFILE_KEYS = ["name", "badge_no", "district", "block", "phc", "sub_centre", "village", "mpw_anm_name"] as const;
const STEPS: { id: Step; label: Key }[] = [
  { id: "review", label: "stepReview" }, { id: "translate", label: "stepTranslate" },
  { id: "standards", label: "stepStandards" }, { id: "publish", label: "stepPublish" },
];

/**
 * Supervisor: a newly uploaded form PDF, read into a draft, in four steps.
 *  1. Check questions: what the reader found; edit, leave out, or add a question it missed.
 *  2. Translate: once, from the language the PDF is printed in into the other two (en / mr / hi).
 *  3. Map to standards: what each answer is in exports (roles, LOINC / SNOMED CT codes).
 *  4. Publish: a summary of what field workers will get; interviews keep the current form until then.
 * Steps are tabs, not a gate: the supervisor can go back and forth at any time.
 */
export function FormDraft({ draft, lang, base, onDraft, onPublished, onDiscarded }: {
  draft: FormInfo; lang: Lang; base: string; onDraft: (d: FormInfo) => void; onPublished: (f: FormInfo) => void; onDiscarded: () => void;
}) {
  const [step, setStep] = useState<Step>("review");
  const [editing, setEditing] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [onlyCheck, setOnlyCheck] = useState(false);
  const [onPdf, setOnPdf] = useState(false); // review on the page images instead of the list
  const [onlyWording, setOnlyWording] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const groups = draft.groups ?? [];
  const [groupMax, setGroupMax] = useState<Record<string, number>>(Object.fromEntries(groups.map((g) => [g.id, g.max ?? 1])));

  const call = async <T,>(fn: () => Promise<T>, then: (r: T) => void) => {
    setBusy(true); setError(null);
    try { then(await fn()); } catch (e) { setError(e instanceof ApiError ? String(e.message) : String(e)); } finally { setBusy(false); }
  };
  const save = (id: string, patch: Record<string, unknown>) =>
    call(() => api<FormInfo>(`${base}/fields/${encodeURIComponent(id)}`, { method: "PATCH", json: patch }), (d) => { onDraft(d); setEditing(null); });
  const translate = () => call(() => api<FormInfo & { translation: Translation }>(`${base}/translate`, { method: "POST" }), (d) => {
    onDraft(d);
    const s = d.translation;
    setNote(t(lang, "translateDone", { memory: s.from_memory, machine: s.machine, remaining: s.remaining }) +
      (s.remaining && !s.model_installed ? " " + t(lang, "translateNoModel") : ""));
  });
  const remove = (id: string) =>
    call(() => api<FormInfo>(`${base}/fields/${encodeURIComponent(id)}`, { method: "DELETE" }), (d) => { onDraft(d); setEditing(null); });
  const [aiNote, setAiNote] = useState<string | null>(null);
  const tidy = () => call(() => api<FormInfo & { ai: Record<string, number | boolean> | null }>(`${base}/tidy`, { method: "POST" }), (d) => {
    onDraft(d);
    const s = d.ai ?? {};
    setAiNote(s.failed ? t(lang, "tidyFailed") : t(lang, "tidyDone", { asked: Number(s.asked ?? 0), dropped: Number(s.dropped ?? 0), worker: Number(s.worker ?? 0) }));
  });
  const setSource = (l: Lang) => call(() => api<FormInfo>(base, { method: "PATCH", json: { source_lang: l } }), onDraft);

  const kept = draft.questions.filter((q) => !q.excluded);
  const toCheck = kept.filter((q) => q.needs_review).length;
  const added = kept.filter((q) => q.added).length;
  const out = draft.questions.length - kept.length;
  const machine = kept.filter((q) => (q.machine?.length ?? 0) > 0).length;
  const suggested = kept.filter((q) => q.worker_suggested).length;
  const source = draft.source_lang ?? "en";
  const targets = LANG_ORDER.filter((l) => l !== source);
  const badge: Record<Step, number> = { review: toCheck, translate: draft.untranslated ?? 0, standards: 0, publish: 0 };

  const list = (qs: Question[]) => (
    <ol className="mt-3 divide-y divide-line rounded-xl border-[1.5px] border-line" data-testid="draft-questions">
      {qs.map((q) => (
        <QuestionRow key={q.id} q={q} lang={lang} busy={busy} editing={editing === q.id}
          onEdit={() => setEditing(q.id)} onCancel={() => setEditing(null)} onSave={(patch) => void save(q.id, patch)}
          onDelete={() => void remove(q.id)} />
      ))}
    </ol>
  );
  const nav = (back: Step | null, next: Step | null) => (
    <div className="sticky bottom-0 z-10 -mx-5 mt-4 flex flex-wrap justify-between gap-2 border-t-[1.5px] border-line bg-surface/95 px-5 py-3 backdrop-blur" data-testid="step-nav">
      {back ? <button className="jw-btn jw-ghost min-h-11 text-sm" onClick={() => setStep(back)}>‹ {t(lang, "prevStep")}</button> : <span />}
      {next && <button className="jw-btn jw-primary min-h-11 text-sm" onClick={() => setStep(next)} data-testid={`to-${next}`}>{t(lang, "nextStep")} ›</button>}
    </div>
  );

  return (
    <section className="jw-card p-5" data-testid="form-draft">
      <p className="jw-label">{t(lang, "draftTitle")}</p>
      <h3 className="jw-serif mt-1 text-[22px] font-medium leading-snug">{draft.title[lang] ?? draft.title.en}</h3>
      <p className="mt-0.5 break-all text-sm text-muted">{draft.source.filename ?? ""}</p>
      <ReaderNotes warnings={draft.warnings} lang={lang} />
      <PdfLinks info={draft} lang={lang} />

      <div className="mt-4 grid grid-cols-2 gap-1.5 md:grid-cols-4" role="tablist" aria-label={t(lang, "draftTitle")}>
        {STEPS.map((s, i) => {
          const on = s.id === step;
          return (
            <button key={s.id} type="button" role="tab" aria-selected={on} onClick={() => setStep(s.id)} data-testid={`step-${s.id}`}
              className={`flex min-h-12 items-center gap-2 rounded-xl border-[1.5px] px-2.5 text-left text-sm transition-colors ${
                on ? "border-primary bg-soft font-semibold" : "border-line bg-surface hover:border-primary-soft"}`}>
              <span className={`grid h-6 w-6 shrink-0 place-items-center rounded-full text-xs font-bold ${on ? "bg-primary text-on-primary" : "bg-bg text-muted"}`}>{i + 1}</span>
              <span className="min-w-0 flex-1 break-words leading-tight">{t(lang, s.label)}</span>
              {badge[s.id] > 0 && <span className="jw-tag shrink-0 bg-rv text-rv-ink">{badge[s.id]}</span>}
            </button>
          );
        })}
      </div>
      {error && <p role="alert" className="mt-2 rounded-xl bg-bad px-3 py-2 text-sm text-bad-ink">{error}</p>}

      {step === "review" && (
        <div role="tabpanel" className="mt-3" data-testid="panel-review">
          <p className="text-xs text-muted">{t(lang, "reviewHelp")}</p>
          <div className="mt-2 flex flex-wrap items-center gap-2 rounded-xl bg-bg p-3 text-sm">
            <span className="flex-1" data-testid="read-summary">{t(lang, "readSummary", { n: draft.questions.length, check: toCheck, added, out })}</span>
            {draft.form_ai && (
              <button type="button" disabled={busy} onClick={() => void tidy()} className="jw-btn jw-outline min-h-11 text-sm"
                title={t(lang, "tidyHelp")} data-testid="tidy-ai">{t(lang, "tidyAi")}</button>
            )}
            {toCheck > 0 && (
              <label className="flex min-h-11 items-center gap-2 text-sm">
                <input type="checkbox" className="h-5 w-5 accent-primary" checked={onlyCheck} onChange={(e) => setOnlyCheck(e.target.checked)} data-testid="only-check" />
                {t(lang, "onlyToCheck")}
              </label>
            )}
          </div>
          {aiNote && <p role="status" className="mt-2 text-sm text-muted" data-testid="tidy-note">{aiNote}</p>}
          {groups.map((g) => (
            <div key={g.id} className="mt-2 flex flex-wrap items-end gap-2 rounded-xl bg-bg p-3 text-sm" data-testid="group-settings">
              <label className="text-xs font-semibold">{t(lang, "groupMax")}
                <input type="number" min={1} max={40} className="jw-input mt-1 min-h-11 w-24 text-sm" value={groupMax[g.id] ?? 1}
                  onChange={(e) => setGroupMax({ ...groupMax, [g.id]: Number(e.target.value) })} data-testid="group-max" />
              </label>
              <button disabled={busy} className="jw-btn jw-ghost min-h-11 text-sm"
                onClick={() => void call(() => api<FormInfo>(base, { method: "PATCH", json: { group_max: { [g.id]: groupMax[g.id] } } }), onDraft)}>
                {t(lang, "saveGroup")}
              </button>
            </div>
          ))}
          <div className="mt-3 grid grid-cols-2 gap-1 rounded-xl bg-bg p-1 text-sm" role="tablist">
            {[false, true].map((pdf) => (
              <button key={String(pdf)} type="button" role="tab" aria-selected={onPdf === pdf} onClick={() => setOnPdf(pdf)}
                data-testid={pdf ? "view-pdf" : "view-list"}
                className={`min-h-11 rounded-lg font-semibold ${onPdf === pdf ? "bg-surface text-ink shadow-sm" : "text-muted"}`}>
                {t(lang, pdf ? "viewPdf" : "viewList")}
              </button>
            ))}
          </div>
          {onPdf ? <PdfMarker base={base} lang={lang} source={source} questions={draft.questions} onDraft={onDraft} />
            : list(onlyCheck ? draft.questions.filter((q) => q.needs_review) : draft.questions)}
          {adding ? (
            <AddQuestion lang={lang} source={source} busy={busy} onCancel={() => setAdding(false)}
              onAdd={(spec) => void call(() => api<FormInfo>(`${base}/fields`, { method: "POST", json: spec }), (d) => { onDraft(d); setAdding(false); })} />
          ) : (
            <button type="button" className="jw-btn jw-outline mt-3 min-h-11 w-full text-sm" onClick={() => setAdding(true)} data-testid="add-question">
              + {t(lang, "notPrintedQ")}
            </button>
          )}
          {nav(null, "translate")}
        </div>
      )}

      {step === "translate" && (
        <div role="tabpanel" className="mt-3" data-testid="panel-translate">
          <div className="grid gap-3 rounded-xl bg-bg p-3 text-sm">
            <label className="text-xs font-semibold">{t(lang, "printedIn")}
              <select className="jw-input mt-1 min-h-11 text-sm" value={source} disabled={busy} data-testid="source-lang"
                onChange={(e) => void setSource(e.target.value as Lang)}>
                {LANG_ORDER.map((l) => <option key={l} value={l}>{t(lang, LANG_KEY[l])}</option>)}
              </select>
            </label>
            <p className="text-xs text-muted">{t(lang, "translateHelp", { langs: targets.map((l) => t(lang, LANG_KEY[l])).join(" + ") })}</p>
            <div className="flex flex-wrap items-center gap-2">
              <button disabled={busy} className="jw-btn jw-primary min-h-11 text-sm" onClick={() => void translate()} data-testid="translate-local">
                {t(lang, "translateLocal")}
              </button>
              <span data-testid="untranslated-count">{t(lang, "untranslatedN", { n: draft.untranslated ?? 0 })}</span>
            </div>
            {note && <p role="status" className="text-xs text-muted" data-testid="translate-note">{note}</p>}
          </div>
          <label className="mt-2 flex min-h-11 items-center gap-2 text-sm">
            <input type="checkbox" className="h-5 w-5 accent-primary" checked={onlyWording} onChange={(e) => setOnlyWording(e.target.checked)} data-testid="only-wording" />
            {t(lang, "onlyUntranslated")}
          </label>
          {list(onlyWording ? kept.filter((q) => (q.untranslated?.length ?? 0) > 0 || (q.machine?.length ?? 0) > 0) : kept)}
          {nav("review", "standards")}
        </div>
      )}

      {step === "standards" && (
        <div role="tabpanel" className="mt-3" data-testid="panel-standards">
          <StandardsMap base={base} lang={lang} />
          {nav("translate", "publish")}
        </div>
      )}

      {step === "publish" && (
        <div role="tabpanel" className="mt-3" data-testid="panel-publish">
          <div className="grid gap-2 rounded-xl bg-bg p-3 text-sm">
            <p className="font-semibold" data-testid="publish-summary">{t(lang, "publishSummary", { n: kept.length, added, out })}</p>
            {(draft.untranslated ?? 0) > 0 && <p className="rounded-lg bg-rv px-3 py-2 text-rv-ink">{t(lang, "publishWarnUntranslated", { n: draft.untranslated ?? 0 })}</p>}
            {machine > 0 && <p className="rounded-lg bg-rv px-3 py-2 text-rv-ink">{t(lang, "publishWarnMachine", { n: machine })}</p>}
            {suggested > 0 && <p className="rounded-lg bg-rv px-3 py-2 text-rv-ink" data-testid="publish-warn-suggested">{t(lang, "suggestedLeft", { n: suggested })}</p>}
            {!(draft.untranslated ?? 0) && !machine && <p className="text-muted">{t(lang, "publishReady")}</p>}
            <p className="text-xs text-muted">{t(lang, "draftHelp")}</p>
          </div>
          <div className="mt-3 flex flex-wrap gap-2">
            <button disabled={busy || kept.length === 0} className="jw-btn jw-primary min-h-12" data-testid="publish-form"
              onClick={() => void call(() => api<FormInfo>(`${base}/publish`, { method: "POST" }), onPublished)}>
              {t(lang, "publishForm")}
            </button>
            <button disabled={busy} className="jw-btn jw-ghost min-h-12" data-testid="discard-draft"
              onClick={() => void call(() => api<void>(base, { method: "DELETE" }), onDiscarded)}>
              {t(lang, "discardDraft")}
            </button>
          </div>
          {nav("standards", null)}
        </div>
      )}
    </section>
  );
}

function QuestionRow({ q, lang, busy, editing, onEdit, onCancel, onSave, onDelete }: {
  q: Question; lang: Lang; busy: boolean; editing: boolean; onEdit: () => void; onCancel: () => void;
  onSave: (patch: Record<string, unknown>) => void; onDelete: () => void;
}) {
  const [confirming, setConfirming] = useState(false);
  return (
    <li className={`px-3 py-2 text-sm ${q.excluded ? "opacity-60" : ""}`} data-testid="draft-question">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <div className="min-w-0">
          <span className="font-semibold">{q.labels?.[lang] ?? q.label}</span>{" "}
          <span className="text-xs text-muted">{q.type}{q.kind ? ` · ${q.kind}` : ""}{q.required ? " · *" : ""}</span>{" "}
          {q.added && <span className="jw-tag bg-soft text-ink" data-testid="added-tag">{t(lang, "addedTag")}</span>}{" "}
          {q.worker && <span className="jw-tag bg-soft text-ink" data-testid="worker-tag">{t(lang, "byWorker")}</span>}{" "}
          {q.worker_suggested && <span className="jw-tag bg-rv text-rv-ink" data-testid="suggested-tag">{t(lang, "suggestedTag")}</span>}{" "}
          {q.ai && <span className="jw-tag bg-rv text-rv-ink" data-testid="ai-tag" title={t(lang, "aiTagHelp")}>{t(lang, "aiTag")}</span>}{" "}
          {q.excluded && <span className="jw-tag bg-line text-ink">{t(lang, "excludedTag")}</span>}{" "}
          {q.fillable && <span className="jw-tag bg-soft text-ink">{t(lang, "fillableTag")}</span>}{" "}
          {q.scored && <span className="jw-tag bg-soft text-ink">{t(lang, "fixedTag")}</span>}{" "}
          {q.group && <span className="jw-tag bg-soft text-ink">{t(lang, "perPersonTag")}</span>}{" "}
          {q.needs_review && <span className="jw-tag bg-rv text-rv-ink" data-testid="ocr-check">{t(lang, "checkTag")}</span>}{" "}
          {!q.excluded && (q.untranslated?.length ?? 0) > 0 && (
            <span className="jw-tag bg-line text-ink">{t(lang, "untranslatedTag", { langs: q.untranslated!.join(", ") })}</span>
          )}{" "}
          {(q.machine?.length ?? 0) > 0 && <span className="jw-tag bg-rv text-rv-ink">{t(lang, "machineTag")}</span>}
          {q.prompt[lang] && <div className="text-xs text-muted">{q.prompt[lang]}</div>}
          {q.excluded && q.ai_note && <div className="text-xs text-rv-ink" data-testid="ai-note">{t(lang, "aiSwitchedOff", { why: q.ai_note })}</div>}
        </div>
        {!editing && !confirming && (
          <div className="flex gap-1">
            <button className="jw-btn jw-ghost min-h-11 text-sm" onClick={onEdit} data-testid="edit-question">{t(lang, "editQuestion")}</button>
            <button className="jw-btn jw-ghost min-h-11 text-sm text-bad-ink" onClick={() => setConfirming(true)} data-testid="delete-question">
              {t(lang, "deleteQuestion")}
            </button>
          </div>
        )}
        {confirming && (
          <div className="flex flex-wrap items-center gap-1" role="group" data-testid="delete-confirm">
            <span className="text-sm">{t(lang, "deleteConfirm")}</span>
            <button disabled={busy} className="jw-btn jw-outline min-h-11 border-bad text-sm text-bad-ink" data-testid="delete-yes"
              onClick={() => { setConfirming(false); onDelete(); }}>{t(lang, "deleteQuestion")}</button>
            <button className="jw-btn jw-ghost min-h-11 text-sm" onClick={() => setConfirming(false)}>{t(lang, "cancel")}</button>
          </div>
        )}
      </div>
      {editing && <QuestionEditor q={q} lang={lang} busy={busy} onCancel={onCancel} onSave={onSave} />}
    </li>
  );
}

/** A question the PDF reader missed: typed in one language (the form's own, by default); translation fills the rest. */
function AddQuestion({ lang, source, busy, onAdd, onCancel }: {
  lang: Lang; source: Lang; busy: boolean; onAdd: (spec: Record<string, unknown>) => void; onCancel: () => void;
}) {
  const [inLang, setInLang] = useState<Lang>(source);
  const [label, setLabel] = useState("");
  const [prompt, setPrompt] = useState("");
  const [type, setType] = useState("text");
  const [required, setRequired] = useState(false);
  const [options, setOptions] = useState<string[]>(["", ""]);
  const choice = type === "choice" || type === "multi";
  const ready = label.trim() && (!choice || options.filter((o) => o.trim()).length >= 2);
  const field = "jw-input mt-1 min-h-11 text-sm";
  const submit = () => onAdd({
    label: { [inLang]: label.trim() }, ...(prompt.trim() ? { prompts: { [inLang]: prompt.trim() } } : {}), type, required,
    ...(choice ? { options: options.filter((o) => o.trim()).map((o) => ({ label: { [inLang]: o.trim() } })) } : {}),
  });
  return (
    <div className="mt-3 grid gap-2 rounded-xl border-[1.5px] border-primary-soft bg-bg p-3" data-testid="add-question-form">
      <h5 className="jw-serif text-base font-medium">{t(lang, "newQuestion2")}</h5>
      <p className="text-xs text-muted">{t(lang, "addedHelp")}</p>
      <div className="grid gap-2 sm:grid-cols-[1fr_10rem]">
        <label className="text-xs font-semibold">{t(lang, "newLabelIn")}
          <input className={field} value={label} lang={inLang} onChange={(e) => setLabel(e.target.value)} data-testid="new-label" data-autofocus />
        </label>
        <label className="text-xs font-semibold">{t(lang, "writtenIn")}
          <select className={field} value={inLang} onChange={(e) => setInLang(e.target.value as Lang)} data-testid="new-lang">
            {LANG_ORDER.map((l) => <option key={l} value={l}>{t(lang, LANG_KEY[l])}</option>)}
          </select>
        </label>
      </div>
      <label className="text-xs font-semibold">{t(lang, "spokenOptional")}
        <input className={field} value={prompt} lang={inLang} onChange={(e) => setPrompt(e.target.value)} data-testid="new-prompt" />
      </label>
      <label className="text-xs font-semibold">{t(lang, "fType")}
        <select className={field} value={type} onChange={(e) => setType(e.target.value)} data-testid="new-type">
          {ADD_TYPES.map((x) => <option key={x} value={x}>{x}</option>)}
        </select>
      </label>
      {choice && (
        <fieldset className="text-xs font-semibold">
          <legend>{t(lang, "fOptions")}</legend>
          {options.map((o, i) => (
            <input key={i} className={field} value={o} lang={inLang} aria-label={`${t(lang, "fOptions")} ${i + 1}`} data-testid="new-option"
              onChange={(e) => setOptions(options.map((x, j) => (j === i ? e.target.value : x)))} />
          ))}
          <button type="button" className="jw-btn jw-ghost mt-1 min-h-11 text-sm" onClick={() => setOptions([...options, ""])}>+ {t(lang, "addOption")}</button>
        </fieldset>
      )}
      <label className="flex min-h-11 items-center gap-2 text-sm">
        <input type="checkbox" className="h-5 w-5 accent-primary" checked={required} onChange={(e) => setRequired(e.target.checked)} />
        {t(lang, "fRequired")}
      </label>
      <div className="flex gap-2">
        <button disabled={busy || !ready} className="jw-btn jw-primary min-h-11 text-sm" onClick={submit} data-testid="add-question-save">{t(lang, "addIt")}</button>
        <button className="jw-btn jw-ghost min-h-11 text-sm" onClick={onCancel}>{t(lang, "cancel")}</button>
      </div>
    </div>
  );
}

function QuestionEditor({ q, lang, busy, onSave, onCancel }: {
  q: Question; lang: Lang; busy: boolean; onSave: (patch: Record<string, unknown>) => void; onCancel: () => void;
}) {
  const [label, setLabel] = useState<Texts>({ ...(q.labels ?? { en: q.label }) });
  const [prompt, setPrompt] = useState<Texts>({ ...q.prompt });
  const [type, setType] = useState(q.type);
  const [kind, setKind] = useState(q.kind ?? "text");
  const [required, setRequired] = useState(q.required ?? false);
  const [include, setInclude] = useState(!q.excluded);
  const [worker, setWorker] = useState(Boolean(q.worker));
  const [prefill, setPrefill] = useState(q.prefill ?? "");
  const [options, setOptions] = useState(q.options.map((o) => ({ value: o.value, label: { ...(o.labels ?? { en: o.label }) } as Texts })));
  const typeEditable = !q.scored && FREE_TYPES.includes(q.type);
  const optionsEditable = !q.scored && (q.type === "choice" || q.type === "multi");

  const submit = () => {
    const patch: Record<string, unknown> = { label, prompts: prompt, required, include };
    if (typeEditable && type !== q.type) patch.type = type;
    if (type === "text" && kind !== (q.kind ?? "text")) patch.kind = kind;
    if (optionsEditable) patch.options = options.filter((o) => (o.label.en ?? "").trim());
    if (!q.scored && (worker !== Boolean(q.worker) || q.worker_suggested)) patch.answered_by = worker ? "worker" : "respondent";
    if (worker && (prefill !== (q.prefill ?? "") || q.worker_suggested)) patch.prefill = prefill;
    onSave(patch);
  };
  const field = "jw-input mt-1 min-h-11 text-sm";
  return (
    <div className="mt-2 grid gap-2 rounded-xl bg-bg p-3" data-testid="question-editor">
      {LANG_ORDER.map((l) => (
        <label key={`l-${l}`} className="text-xs font-semibold">{t(lang, "fLabel")} ({l})
          <input className={field} value={label[l] ?? ""} lang={l} onChange={(e) => setLabel({ ...label, [l]: e.target.value })} data-testid={`label-${l}`} />
        </label>
      ))}
      {LANG_ORDER.map((l) => (
        <label key={`p-${l}`} className="text-xs font-semibold">{t(lang, "fPrompt")} ({l})
          <input className={field} value={prompt[l] ?? ""} lang={l} onChange={(e) => setPrompt({ ...prompt, [l]: e.target.value })} data-testid={`prompt-${l}`} />
        </label>
      ))}
      {typeEditable && (
        <label className="text-xs font-semibold">{t(lang, "fType")}
          <select className={field} value={type} onChange={(e) => setType(e.target.value)} data-testid="type-select">
            {FREE_TYPES.map((x) => <option key={x} value={x}>{x}</option>)}
          </select>
        </label>
      )}
      {type === "text" && (
        <label className="text-xs font-semibold">{t(lang, "fKind")}
          <select className={field} value={kind} onChange={(e) => setKind(e.target.value)} data-testid="kind-select">
            {KINDS.map((x) => <option key={x} value={x}>{x}</option>)}
          </select>
        </label>
      )}
      {optionsEditable && (
        <fieldset className="text-xs font-semibold">
          <legend>{t(lang, "fOptions")}</legend>
          {options.map((o, i) => (
            <div key={i} className="grid gap-1 sm:grid-cols-3">
              {LANG_ORDER.map((l) => (
                <input key={l} className={field} value={o.label[l] ?? ""} lang={l} aria-label={`${t(lang, "fOptions")} ${i + 1} (${l})`}
                  data-testid={l === "en" ? "option-input" : `option-input-${l}`}
                  onChange={(e) => setOptions(options.map((x, j) => (j === i ? { ...x, label: { ...x.label, [l]: e.target.value } } : x)))} />
              ))}
            </div>
          ))}
          <button type="button" className="jw-btn jw-ghost mt-1 min-h-11 text-sm" data-testid="add-option"
            onClick={() => setOptions([...options, { value: "", label: { en: "" } }])}>+ {t(lang, "addOption")}</button>
        </fieldset>
      )}
      {!q.scored && (
        <fieldset className="text-xs font-semibold" data-testid="answered-by">
          <legend>{t(lang, "answeredBy")}</legend>
          <div className="mt-1 flex gap-2">
            {([false, true] as const).map((w) => (
              <label key={String(w)} className={`jw-btn min-h-11 flex-1 text-sm ${worker === w ? "jw-primary" : "jw-ghost"}`}>
                <input type="radio" className="sr-only" name={`by-${q.id}`} checked={worker === w} onChange={() => setWorker(w)}
                  data-testid={w ? "by-worker" : "by-family"} />
                {t(lang, w ? "byWorker" : "byFamily")}
              </label>
            ))}
          </div>
        </fieldset>
      )}
      {worker && (
        <label className="text-xs font-semibold">{t(lang, "fillFrom")}
          <select className={field} value={prefill} onChange={(e) => setPrefill(e.target.value)} data-testid="prefill-select">
            <option value="">{t(lang, "typedEach")}</option>
            {type === "date" && <option value="today">{t(lang, "todayDate")}</option>}
            {type === "text" && PROFILE_KEYS.map((k) => <option key={k} value={`user.${k}`}>{t(lang, `prof_${k}`)}</option>)}
          </select>
        </label>
      )}
      <label className="flex min-h-11 items-center gap-2 text-sm">
        <input type="checkbox" className="h-5 w-5 accent-primary" checked={required} onChange={(e) => setRequired(e.target.checked)} data-testid="required-check" />
        {t(lang, "fRequired")}
      </label>
      <label className="flex min-h-11 items-center gap-2 text-sm">
        <input type="checkbox" className="h-5 w-5 accent-primary" checked={include} onChange={(e) => setInclude(e.target.checked)} data-testid="include-check" />
        {t(lang, "fInclude")}
      </label>
      <div className="flex gap-2">
        <button disabled={busy} className="jw-btn jw-primary min-h-11 text-sm" onClick={submit} data-testid="save-question">{t(lang, "saveQuestion")}</button>
        <button className="jw-btn jw-ghost min-h-11 text-sm" onClick={onCancel}>{t(lang, "cancel")}</button>
      </div>
    </div>
  );
}

/** What the PDF reader noted while reading the form: folded away, each note once, long links shortened to their site. */
export function ReaderNotes({ warnings, lang }: { warnings: string[]; lang: Lang }) {
  if (!warnings.length) return null;
  const counts = new Map<string, number>();
  for (const w of warnings) {
    const short = w.replace(/https?:\/\/([^/\s'"]+)[^\s'"]*/g, "$1");
    counts.set(short, (counts.get(short) ?? 0) + 1);
  }
  return (
    <details className="mt-3 rounded-xl bg-rv px-3 py-2 text-sm text-rv-ink" data-testid="reader-notes">
      <summary className="min-h-11 cursor-pointer py-2 font-semibold">
        {t(lang, "readerNotes", { n: warnings.length, u: counts.size })}
      </summary>
      <ul className="mt-1 list-disc space-y-1 pb-1 pl-5 text-xs">
        {[...counts].map(([w, n]) => <li key={w} data-testid="reader-note">{w}{n > 1 && <b> ×{n}</b>}</li>)}
      </ul>
    </details>
  );
}
