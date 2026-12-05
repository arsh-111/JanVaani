import { useEffect, useRef, useState } from "react";
import { api, ApiError, auth } from "../lib/api";
import { t, type Lang } from "../lib/i18n";
import { FormDraft } from "./FormDraft";

type Texts = Partial<Record<Lang, string>>;
export interface Question {
  id: string; section: string; type: string; label: string; prompt: Texts; page: number; generated: boolean;
  options: { value?: string; label: string; labels?: Texts; score: number | null; on_pdf: boolean }[];
  applies_if: Record<string, unknown> | null; applies_text?: Texts | null;
  labels?: Texts; kind?: string | null; required?: boolean; excluded?: boolean; scored?: boolean; fillable?: boolean;
}
export interface FormInfo {
  version: string; title: Texts; uploaded: boolean; draft?: boolean;
  source: { filename?: string; page_count?: number; form_pages?: number[] };
  scoring: { high_risk_above?: number | null; enabled?: boolean }; warnings: string[]; questions: Question[];
}

const pdfLink = (kind: string, v: string) =>
  `/api/forms/official/${kind}.pdf?token=${encodeURIComponent(auth.token || "")}&v=${encodeURIComponent(v)}`;

/** Supervisor panel: the official PDF that the questionnaire is read from (and that gets filled). */
export function OfficialForm({ lang, onChanged }: { lang: Lang; onChanged?: (f: FormInfo) => void }) {
  const [info, setInfo] = useState<FormInfo | null>(null);
  const [draft, setDraft] = useState<FormInfo | null>(null); // an uploaded PDF waiting for review / publish
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const [open, setOpen] = useState(false);
  const file = useRef<HTMLInputElement>(null);

  useEffect(() => {
    void api<FormInfo>("/api/forms/official").then(setInfo).catch(() => setInfo(null));
    void api<FormInfo>("/api/forms/draft").then(setDraft).catch(() => setDraft(null)); // 404 = no draft
  }, []);

  const done = (f: FormInfo) => { setInfo(f); setOpen(true); setMsg({ kind: "ok", text: t(lang, "formChanged") }); onChanged?.(f); };

  async function upload(f: File) {
    setBusy(true); setMsg(null);
    try {
      const d = await api<FormInfo>("/api/forms/official", {
        method: "POST", body: f, headers: { "Content-Type": "application/pdf", "X-Filename": f.name },
      });
      setDraft(d);
      setMsg({ kind: "ok", text: t(lang, "draftReady", { n: d.questions.length }) });
    } catch (e) {
      setMsg({ kind: "err", text: e instanceof ApiError ? String(e.message) : String(e) });
    } finally {
      setBusy(false);
      if (file.current) file.current.value = "";
    }
  }

  async function reset() {
    setBusy(true); setMsg(null);
    try { done(await api<FormInfo>("/api/forms/official", { method: "DELETE" })); }
    catch (e) { setMsg({ kind: "err", text: String(e) }); }
    finally { setBusy(false); }
  }

  if (!info) return null;
  const sections: [string, Question[]][] = [];
  for (const q of info.questions) {
    const last = sections[sections.length - 1];
    if (last && last[0] === q.section) last[1].push(q); else sections.push([q.section, [q]]);
  }
  const formPages = info.source.form_pages?.length ?? 0;

  return (
    <section className="jw-card p-5" data-testid="official-form">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h3 className="jw-serif text-xl font-medium">{t(lang, "officialForm")}</h3>
          <p className="text-sm text-muted">
            {info.source.filename ?? "—"}{" "}
            <span className={`jw-tag ${info.uploaded ? "bg-ok text-ok-ink" : "bg-line text-ink"}`}>
              {info.uploaded ? t(lang, "uploadedBadge") : t(lang, "bundled")}
            </span>
          </p>
          <p className="text-sm text-muted" data-testid="questions-read">
            {t(lang, "questionsRead", { n: info.questions.length, pages: formPages })}
            {info.scoring.enabled !== false && info.scoring.high_risk_above != null ? ` · score > ${info.scoring.high_risk_above} = high risk` : ""}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <input ref={file} type="file" accept="application/pdf,.pdf" className="hidden" data-testid="pdf-input"
            onChange={(e) => { const f = e.target.files?.[0]; if (f) void upload(f); }} />
          <button disabled={busy} onClick={() => file.current?.click()}
            className="jw-btn jw-primary min-h-12 text-sm">
            {busy ? t(lang, "uploading") : t(lang, "uploadPdf")}
          </button>
          {info.uploaded && (
            <button disabled={busy} onClick={() => void reset()} className="jw-btn jw-ghost min-h-12 text-sm">
              {t(lang, "resetForm")}
            </button>
          )}
        </div>
      </div>
      <p className="mt-2 text-xs text-muted">{t(lang, "officialFormHelp")}</p>
      {msg && (
        <p role="status" className={`mt-2 rounded-xl px-3 py-2 text-sm ${msg.kind === "ok" ? "bg-ok text-ok-ink" : "bg-bad text-bad-ink"}`}>
          {msg.text}
        </p>
      )}
      {info.warnings.length > 0 && (
        <ul className="mt-2 list-disc pl-5 text-xs text-rv-ink">{info.warnings.map((w) => <li key={w}>{w}</li>)}</ul>
      )}
      {draft && (
        <div className="mt-3">
          <FormDraft draft={draft} lang={lang} onDraft={setDraft}
            onPublished={(f) => { setDraft(null); done(f); }}
            onDiscarded={(f) => { setDraft(null); setInfo(f); setMsg(null); }} />
        </div>
      )}
      <div className="mt-3 flex flex-wrap gap-2 text-sm">
        {(["template", "sample", "overlay", "grid"] as const).map((k) => (
          <a key={k} href={pdfLink(k, info.version)} target="_blank" rel="noreferrer"
            className="flex min-h-11 items-center rounded-full border-[1.5px] border-line px-4 font-semibold text-primary-dark hover:border-primary-soft">
            {t(lang, k === "template" ? "viewOfficial" : k === "sample" ? "sampleFill" : k)}
          </a>
        ))}
        <button onClick={() => setOpen(!open)} className="min-h-11 rounded-full border-[1.5px] border-line px-4 font-semibold hover:border-primary-soft" aria-expanded={open}>
          {open ? "▾" : "▸"} {info.questions.length}
        </button>
      </div>
      {open && (
        <div className="mt-3 max-h-[28rem] overflow-y-auto rounded-2xl border-[1.5px] border-line" data-testid="question-list">
          {sections.map(([sec, qs]) => (
            <div key={sec}>
              <div className="jw-label sticky top-0 bg-bg px-3 py-1.5">{sec}</div>
              <ol className="divide-y divide-line">
                {qs.map((q) => (
                  <li key={q.id} className="px-3 py-2 text-sm">
                    <div className="flex flex-wrap items-baseline gap-x-2">
                      <span className="font-semibold">{q.label}</span>
                      <span className="text-xs text-muted">{q.type} · {t(lang, "pageN", { n: q.page })}</span>
                      {q.applies_if && (
                        <span className="jw-tag bg-soft text-ink">
                          {t(lang, "onlyIf", { cond: q.applies_text?.[lang] ?? q.applies_text?.en ?? "" })}
                        </span>
                      )}
                      {q.generated && <span className="jw-tag bg-rv text-rv-ink">{t(lang, "newQuestion")}</span>}
                    </div>
                    {q.prompt[lang] && <div className="text-xs text-muted">🗣 {q.prompt[lang]}</div>}
                    {q.options.length > 0 && (
                      <div className="mt-1 flex flex-wrap gap-1">
                        {q.options.map((o) => (
                          <span key={o.label} className={`rounded-full border-[1.5px] border-line px-2 text-xs ${o.on_pdf ? "" : "border-dashed text-muted"}`}
                            title={o.on_pdf ? "" : t(lang, "notPrinted")}>
                            {o.label}{o.score != null && o.on_pdf && q.type !== "multi" ? ` = ${o.score}` : ""}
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
      )}
    </section>
  );
}
