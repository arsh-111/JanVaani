import { useState } from "react";
import { api, ApiError } from "../lib/api";
import { t, type Lang } from "../lib/i18n";
import type { FormInfo, Question } from "./OfficialForm";

type Texts = Partial<Record<Lang, string>>;
const LANG_ORDER: Lang[] = ["en", "mr", "hi"];
/** Free-answer types a supervisor may switch between (choice / yes-no / scored questions keep the PDF's type). */
const FREE_TYPES = ["text", "int", "number", "date", "phone", "pincode", "email", "identifier"];
const KINDS = ["person_name", "place", "facility", "address", "text"];

/**
 * Supervisor: a newly uploaded form PDF, read into a draft. Each question can be checked and edited (label,
 * spoken question in mr/hi/en, answer type, kind of text, required, options, ask or leave out) before the draft is
 * published. Interviews keep using the current form until then.
 */
export function FormDraft({ draft, lang, onDraft, onPublished, onDiscarded }: {
  draft: FormInfo; lang: Lang; onDraft: (d: FormInfo) => void; onPublished: (f: FormInfo) => void; onDiscarded: (f: FormInfo) => void;
}) {
  const [editing, setEditing] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const call = async <T,>(fn: () => Promise<T>, then: (r: T) => void) => {
    setBusy(true); setError(null);
    try { then(await fn()); } catch (e) { setError(e instanceof ApiError ? String(e.message) : String(e)); } finally { setBusy(false); }
  };
  const save = (id: string, patch: Record<string, unknown>) =>
    call(() => api<FormInfo>(`/api/forms/draft/fields/${id}`, { method: "PATCH", json: patch }), (d) => { onDraft(d); setEditing(null); });

  const kept = draft.questions.filter((q) => !q.excluded).length;
  return (
    <section className="rounded-2xl border-[1.5px] border-primary-soft bg-surface p-4" data-testid="form-draft">
      <h4 className="jw-serif text-lg font-medium">{t(lang, "draftTitle")}</h4>
      <p className="text-sm text-muted">{draft.title[lang] ?? draft.title.en} · {draft.source.filename ?? ""}</p>
      <p className="mt-1 text-xs text-muted">{t(lang, "draftHelp")}</p>
      {draft.warnings.length > 0 && (
        <ul className="mt-2 list-disc pl-5 text-xs text-rv-ink">{draft.warnings.map((w) => <li key={w}>{w}</li>)}</ul>
      )}
      {error && <p role="alert" className="mt-2 rounded-xl bg-bad px-3 py-2 text-sm text-bad-ink">{error}</p>}
      <ol className="mt-3 divide-y divide-line rounded-xl border-[1.5px] border-line" data-testid="draft-questions">
        {draft.questions.map((q) => (
          <li key={q.id} className={`px-3 py-2 text-sm ${q.excluded ? "opacity-60" : ""}`} data-testid="draft-question">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <div className="min-w-0">
                <span className="font-semibold">{q.labels?.[lang] ?? q.label}</span>{" "}
                <span className="text-xs text-muted">{q.type}{q.kind ? ` · ${q.kind}` : ""}{q.required ? " · *" : ""}</span>{" "}
                {q.excluded && <span className="jw-tag bg-line text-ink">{t(lang, "excludedTag")}</span>}{" "}
                {q.fillable && <span className="jw-tag bg-soft text-ink">{t(lang, "fillableTag")}</span>}{" "}
                {q.scored && <span className="jw-tag bg-soft text-ink">{t(lang, "fixedTag")}</span>}
                {q.prompt[lang] && <div className="text-xs text-muted">{q.prompt[lang]}</div>}
              </div>
              {editing !== q.id && (
                <button className="jw-btn jw-ghost min-h-11 text-sm" onClick={() => setEditing(q.id)} data-testid="edit-question">
                  {t(lang, "editQuestion")}
                </button>
              )}
            </div>
            {editing === q.id && (
              <QuestionEditor q={q} lang={lang} busy={busy} onCancel={() => setEditing(null)} onSave={(patch) => void save(q.id, patch)} />
            )}
          </li>
        ))}
      </ol>
      <div className="mt-3 flex flex-wrap gap-2">
        <button disabled={busy || kept === 0} className="jw-btn jw-primary min-h-12" data-testid="publish-form"
          onClick={() => void call(() => api<FormInfo>("/api/forms/draft/publish", { method: "POST" }), onPublished)}>
          {t(lang, "publishForm")}
        </button>
        <button disabled={busy} className="jw-btn jw-ghost min-h-12" data-testid="discard-draft"
          onClick={() => void call(() => api<FormInfo>("/api/forms/draft", { method: "DELETE" }), onDiscarded)}>
          {t(lang, "discardDraft")}
        </button>
      </div>
    </section>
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
  const [options, setOptions] = useState(q.options.map((o) => ({ value: o.value, label: { ...(o.labels ?? { en: o.label }) } as Texts })));
  const typeEditable = !q.scored && FREE_TYPES.includes(q.type);
  const optionsEditable = !q.scored && (q.type === "choice" || q.type === "multi");

  const submit = () => {
    const patch: Record<string, unknown> = { label, prompts: prompt, required, include };
    if (typeEditable && type !== q.type) patch.type = type;
    if (type === "text" && kind !== (q.kind ?? "text")) patch.kind = kind;
    if (optionsEditable) patch.options = options.filter((o) => (o.label.en ?? "").trim());
    onSave(patch);
  };
  const field = "jw-input mt-1 min-h-11 text-sm";
  return (
    <div className="mt-2 grid gap-2 rounded-xl bg-bg p-3" data-testid="question-editor">
      {LANG_ORDER.map((l) => (
        <label key={`l-${l}`} className="text-xs font-semibold">{t(lang, "fLabel")} ({l})
          <input className={field} value={label[l] ?? ""} onChange={(e) => setLabel({ ...label, [l]: e.target.value })} data-testid={`label-${l}`} />
        </label>
      ))}
      {LANG_ORDER.map((l) => (
        <label key={`p-${l}`} className="text-xs font-semibold">{t(lang, "fPrompt")} ({l})
          <input className={field} value={prompt[l] ?? ""} onChange={(e) => setPrompt({ ...prompt, [l]: e.target.value })} data-testid={`prompt-${l}`} />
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
            <input key={i} className={field} value={o.label.en ?? ""} data-testid="option-input"
              onChange={(e) => setOptions(options.map((x, j) => (j === i ? { ...x, label: { ...x.label, en: e.target.value } } : x)))} />
          ))}
          <button type="button" className="jw-btn jw-ghost mt-1 min-h-11 text-sm" data-testid="add-option"
            onClick={() => setOptions([...options, { value: "", label: { en: "" } }])}>+ {t(lang, "addOption")}</button>
        </fieldset>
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
