import { useEffect, useRef, useState } from "react";
import { api, ApiError, auth } from "../lib/api";
import { t, type Lang } from "../lib/i18n";
import { FormDraft } from "./FormDraft";
import { Icon } from "./icons";
import { SectionHeader } from "./SectionHeader";
import { UploadProgress, type Progress } from "./UploadProgress";

type Texts = Partial<Record<Lang, string>>;
export interface Question {
  id: string; section: string; type: string; label: string; prompt: Texts; page: number; generated: boolean;
  options: { value?: string; label: string; labels?: Texts; score: number | null; on_pdf: boolean; code?: string | null }[];
  applies_if: Record<string, unknown> | null; applies_text?: Texts | null;
  labels?: Texts; kind?: string | null; required?: boolean; excluded?: boolean; scored?: boolean; fillable?: boolean;
  group?: string | null; needs_review?: boolean; confidence?: number | null; untranslated?: string[]; machine?: string[];
  added?: boolean;
  worker?: boolean; prefill?: string | null; worker_suggested?: boolean; // answered by the interviewer themselves
  ai?: boolean; ai_note?: string | null; // tidied by form AI (suggestions to check); ai_note: why it was switched off
}
export interface FormInfo {
  version: string; title: Texts; uploaded: boolean; draft?: boolean;
  source: { filename?: string; page_count?: number; form_pages?: number[] };
  scoring: { high_risk_above?: number | null; enabled?: boolean }; warnings: string[]; questions: Question[];
  form_id?: string; library_version?: number; status?: string; builtin?: boolean;
  groups?: { id: string; max?: number; rows?: number; count_field?: string }[]; untranslated?: number;
  source_lang?: Lang; deva_lang?: Lang;
  form_ai?: boolean; // Groq can tidy and translate this draft
}
export interface VersionRow { form_id: string; version: number; status: string; builtin: boolean; filename: string; question_count: number }
export interface LibraryForm {
  form_id: string; version: number | null; title: Texts; short_title: Texts; status: string; question_count: number;
  builtin: boolean; groups: { id: string; max?: number }[]; default?: boolean; versions?: VersionRow[];
}

export const versionBase = (formId: string, version: number) => `/api/forms/${encodeURIComponent(formId)}/versions/${version}`;
const pdfLink = (formId: string, version: number, kind: string) =>
  `${versionBase(formId, version)}/${kind}.pdf?token=${encodeURIComponent(auth.token || "")}`;
const txt = (x: Texts | undefined, lang: Lang) => x?.[lang] ?? x?.en ?? "";

/**
 * Supervisor: the form library. Every form PDF uploaded becomes a draft version to check and edit, then a published
 * version field workers can start interviews on. Published versions are never changed: "Edit" makes a new draft
 * copy, and interviews already started stay on the version they began with.
 */
export function FormLibrary({ lang, onDrafts }: { lang: Lang; onDrafts?: (n: number) => void }) {
  const [forms, setForms] = useState<LibraryForm[] | null>(null);
  const [open, setOpen] = useState<FormInfo | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const file = useRef<HTMLInputElement>(null);
  const uploadFor = useRef<string | null>(null); // a new version of this form, else a new form
  const [progress, setProgress] = useState<Progress | null>(null);

  const refresh = () => api<LibraryForm[]>("/api/forms").then(setForms).catch(() => setForms([]));
  useEffect(() => { void refresh(); }, []);
  useEffect(() => { onDrafts?.((forms ?? []).filter((f) => f.versions?.some((v) => v.status === "draft")).length); }, [forms, onDrafts]);

  const run = async <T,>(fn: () => Promise<T>, then?: (r: T) => void) => {
    setBusy(true); setMsg(null);
    try { const r = await fn(); then?.(r); } catch (e) { setMsg({ kind: "err", text: e instanceof ApiError ? String(e.message) : String(e) }); }
    finally { setBusy(false); }
  };

  // Two real steps, so the progress window never guesses: read the PDF (AI tidy held back), then tidy it with AI.
  const upload = (f: File) => run(async () => {
    setProgress({ name: f.name, step: "read", ai: false });
    const q = new URLSearchParams({ ai: "0", ...(uploadFor.current ? { form_id: uploadFor.current } : {}) });
    let d = await api<FormInfo>(`/api/forms?${q}`, { method: "POST", body: f, headers: { "Content-Type": "application/pdf", "X-Filename": f.name } });
    setOpen(d); void refresh();
    let note: string | undefined;
    if (d.form_ai && d.form_id && d.library_version != null) {
      setProgress({ name: f.name, step: "ai", ai: true, found: d.questions.length });
      try {
        const r = await api<FormInfo & { ai: Record<string, number | boolean> | null }>(`${versionBase(d.form_id, d.library_version)}/tidy`, { method: "POST" });
        const s = r.ai ?? {};
        note = s.failed ? t(lang, "tidyFailed") : t(lang, "tidyDone", { asked: Number(s.asked ?? 0), dropped: Number(s.dropped ?? 0), worker: Number(s.worker ?? 0) });
        d = r; setOpen(r);
      } catch { note = t(lang, "tidyFailed"); } // the draft stays as read; "Tidy with AI" can run it again
    }
    setProgress({ name: f.name, step: "done", ai: !!d.form_ai, found: d.questions.length, note });
    return d;
  }, (d) => setMsg({ kind: "ok", text: t(lang, "draftReady", { n: d.questions.length }) }))
    .finally(() => {
      setProgress((p) => (p?.step === "done" ? p : null)); // a failed upload: its message shows on the page
      if (file.current) file.current.value = ""; uploadFor.current = null;
    });
  const progressModal = progress && <UploadProgress lang={lang} p={progress} onClose={() => setProgress(null)} />;

  const openVersion = (formId: string, version: number) => run(() => api<FormInfo>(versionBase(formId, version)), setOpen);
  const pick = (formId: string | null) => { uploadFor.current = formId; file.current?.click(); };
  const archive = (f: LibraryForm) => run(() => api(`/api/forms/${encodeURIComponent(f.form_id)}/archive`,
    { method: "POST", json: { archived: f.status !== "archived" } }), () => void refresh());
  const archiveButton = (f: LibraryForm) => (
    <button className="jw-btn jw-ghost min-h-11 text-sm" disabled={busy} data-testid="archive-form" onClick={() => void archive(f)}>
      {t(lang, f.status === "archived" ? "unarchiveForm" : "archiveForm")}
    </button>
  );
  const input = (
    <input ref={file} type="file" accept="application/pdf,.pdf" className="hidden" data-testid="pdf-input"
      onChange={(e) => { const f = e.target.files?.[0]; if (f) void upload(f); }} />
  );
  const status = msg && (
    <p role="status" className={`mb-3 rounded-xl px-3 py-2 text-sm ${msg.kind === "ok" ? "bg-ok text-ok-ink" : "bg-bad text-bad-ink"}`}>{msg.text}</p>
  );

  // A form being reviewed gets the whole section: a screen of its own, not a panel inside the list.
  if (open && open.form_id && open.library_version != null) {
    const row = forms?.find((f) => f.form_id === open.form_id);
    const close = () => { setOpen(null); setMsg(null); };
    return (
      <section data-testid="form-library">
        {input}
        {progressModal}
        <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
          <button className="jw-btn jw-ghost flex min-h-11 items-center gap-1 text-sm" onClick={close} data-testid="back-to-forms">
            <Icon name="back" className="h-4 w-4" /> {t(lang, "backToForms")}
          </button>
          <div className="flex flex-wrap items-center gap-1.5">
            {row?.status === "archived" && <span className="jw-tag bg-line text-ink">{t(lang, "archivedTag")}</span>}
            {row && archiveButton(row)}
          </div>
        </div>
        {status}
        {open.status === "draft" ? (
          <FormDraft draft={open} lang={lang} base={versionBase(open.form_id, open.library_version)} onDraft={setOpen}
            onPublished={() => { setOpen(null); void refresh(); setMsg({ kind: "ok", text: t(lang, "formPublishedMsg") }); }}
            onDiscarded={() => { setOpen(null); void refresh(); }} />
        ) : (
          <PublishedForm info={open} lang={lang} busy={busy} onClose={close}
            onEdit={() => void run(() => api<FormInfo>(`${versionBase(open.form_id!, open.library_version!)}/edit`, { method: "POST" }),
              (d) => { setOpen(d); void refresh(); })} />
        )}
      </section>
    );
  }

  return (
    <section data-testid="form-library">
      {input}
      {progressModal}
      <SectionHeader title={t(lang, "formLibrary")} help={t(lang, "formLibraryHelp")} action={
        <button disabled={busy} onClick={() => pick(null)} className="jw-btn jw-primary min-h-12 text-sm" data-testid="upload-form">
          {busy ? t(lang, "uploading") : t(lang, "uploadNewForm")}
        </button>} />
      {status}

      <ul className="jw-card divide-y divide-line p-0" data-testid="form-list">
        {(forms ?? []).map((f) => {
          const draft = f.versions?.find((v) => v.status === "draft");
          return (
            <li key={f.form_id} className="flex flex-wrap items-center justify-between gap-3 px-5 py-4" data-testid="form-row">
              <div className="min-w-0">
                <div className="font-semibold">{txt(f.short_title, lang) || f.form_id}</div>
                <div className="flex flex-wrap gap-1 text-xs text-muted">
                  {f.version != null && <span className="jw-tag bg-ok text-ok-ink">{t(lang, "publishedV", { n: f.version })}</span>}
                  {draft && <span className="jw-tag bg-rv text-rv-ink">{t(lang, "draftV", { n: draft.version })}</span>}
                  {f.status === "archived" && <span className="jw-tag bg-line text-ink">{t(lang, "archivedTag")}</span>}
                  <span>{t(lang, "formQuestionsN", { n: f.question_count })}</span>
                  {f.groups.map((g) => <span key={g.id}>· {t(lang, "membersUpTo", { n: g.max ?? 1 })}</span>)}
                </div>
              </div>
              <div className="flex flex-wrap gap-1.5">
                {draft && <button className="jw-btn jw-primary min-h-11 text-sm" disabled={busy} data-testid="review-draft"
                  onClick={() => void openVersion(f.form_id, draft.version)}>{t(lang, "reviewDraft")}</button>}
                {f.version != null && <button className="jw-btn jw-ghost min-h-11 text-sm" disabled={busy} data-testid="open-form"
                  onClick={() => void openVersion(f.form_id, f.version!)}>{t(lang, "openForm")}</button>}
                <button className="jw-btn jw-ghost min-h-11 text-sm" disabled={busy} onClick={() => pick(f.form_id)}>{t(lang, "uploadNewVersion")}</button>
                {archiveButton(f)}
              </div>
            </li>
          );
        })}
      </ul>

    </section>
  );
}

/** A published (or retired) version: what was read, the PDFs, and "Edit" (= a new draft copy). */
function PublishedForm({ info, lang, busy, onEdit, onClose }: { info: FormInfo; lang: Lang; busy: boolean; onEdit: () => void; onClose: () => void }) {
  const sections: [string, Question[]][] = [];
  for (const q of info.questions) {
    const last = sections[sections.length - 1];
    if (last && last[0] === q.section) last[1].push(q); else sections.push([q.section, [q]]);
  }
  const formPages = info.source.form_pages?.length ?? 0;
  return (
    <section className="jw-card p-5" data-testid="published-form">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h4 className="jw-serif text-lg font-medium">{txt(info.title, lang)}</h4>
          <p className="text-sm text-muted" data-testid="questions-read">
            {info.source.filename ?? ""} · {t(lang, "questionsRead", { n: info.questions.length, pages: formPages })}
            {info.scoring.enabled !== false && info.scoring.high_risk_above != null ? ` · score > ${info.scoring.high_risk_above} = high risk` : ""}
          </p>
        </div>
        <div className="flex gap-1.5">
          <button className="jw-btn jw-primary min-h-11 text-sm" disabled={busy} onClick={onEdit} data-testid="edit-form">{t(lang, "editForm")}</button>
          <button className="jw-btn jw-ghost min-h-11 text-sm" onClick={onClose}>{t(lang, "closeForm")}</button>
        </div>
      </div>
      <PdfLinks info={info} lang={lang} />
      <div className="mt-3 max-h-[28rem] overflow-y-auto rounded-2xl border-[1.5px] border-line" data-testid="question-list">
        {sections.map(([sec, qs]) => (
          <div key={sec}>
            <div className="jw-label sticky top-0 bg-bg px-3 py-1.5">{sec}</div>
            <ol className="divide-y divide-line">
              {qs.map((q) => (
                <li key={q.id} className="px-3 py-2 text-sm">
                  <div className="flex flex-wrap items-baseline gap-x-2">
                    <span className="font-semibold">{q.labels?.[lang] ?? q.label}</span>
                    <span className="text-xs text-muted">{q.type} · {t(lang, "pageN", { n: q.page })}</span>
                    {q.group && <span className="jw-tag bg-soft text-ink">{t(lang, "perPersonTag")}</span>}
                    {q.applies_if && <span className="jw-tag bg-soft text-ink">{t(lang, "onlyIf", { cond: q.applies_text?.[lang] ?? q.applies_text?.en ?? "" })}</span>}
                    {q.generated && <span className="jw-tag bg-rv text-rv-ink">{t(lang, "newQuestion")}</span>}
                  </div>
                  {q.prompt[lang] && <div className="text-xs text-muted">{q.prompt[lang]}</div>}
                  {q.options.length > 0 && (
                    <div className="mt-1 flex flex-wrap gap-1">
                      {q.options.map((o) => (
                        <span key={o.value ?? o.label} className={`rounded-full border-[1.5px] border-line px-2 text-xs ${o.on_pdf ? "" : "border-dashed text-muted"}`}
                          title={o.on_pdf ? "" : t(lang, "notPrinted")}>
                          {o.code ? `${o.code} · ` : ""}{o.labels?.[lang] ?? o.label}{o.score != null && o.on_pdf && q.type !== "multi" ? ` = ${o.score}` : ""}
                        </span>
                      ))}
                    </div>
                  )}
                </li>
              ))}
            </ol>
          </div>
        ))}
      </div>
    </section>
  );
}

export function PdfLinks({ info, lang }: { info: FormInfo; lang: Lang }) {
  if (!info.form_id || info.library_version == null) return null;
  return (
    <div className="mt-3 flex flex-wrap gap-2 text-sm">
      {(["template", "sample", "overlay", "grid"] as const).map((k) => (
        <a key={k} href={pdfLink(info.form_id!, info.library_version!, k)} target="_blank" rel="noreferrer"
          className="flex min-h-11 items-center rounded-full border-[1.5px] border-line px-4 font-semibold text-primary-dark hover:border-primary-soft">
          {t(lang, k === "template" ? "viewOfficial" : k === "sample" ? "sampleFill" : k)}
        </a>
      ))}
    </div>
  );
}
