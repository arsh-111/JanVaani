import { useEffect, useRef, useState } from "react";
import { api, ApiError, auth } from "../lib/api";
import { t, type Lang } from "../lib/i18n";

type Texts = Partial<Record<Lang, string>>;
interface Question {
  id: string; section: string; type: string; label: string; prompt: Texts; page: number; generated: boolean;
  options: { label: string; score: number | null; on_pdf: boolean }[]; applies_if: { field: string; equals: string } | null;
}
export interface FormInfo {
  version: string; title: Texts; uploaded: boolean;
  source: { filename?: string; page_count?: number; form_pages?: number[] };
  scoring: { high_risk_above?: number }; warnings: string[]; questions: Question[];
}

const pdfLink = (kind: string, v: string) =>
  `/api/forms/official/${kind}.pdf?token=${encodeURIComponent(auth.token || "")}&v=${encodeURIComponent(v)}`;

/** Supervisor panel: the official PDF that the questionnaire is read from (and that gets filled). */
export function OfficialForm({ lang, onChanged }: { lang: Lang; onChanged?: (f: FormInfo) => void }) {
  const [info, setInfo] = useState<FormInfo | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const [open, setOpen] = useState(false);
  const file = useRef<HTMLInputElement>(null);

  useEffect(() => { void api<FormInfo>("/api/forms/official").then(setInfo).catch(() => setInfo(null)); }, []);

  const done = (f: FormInfo) => { setInfo(f); setOpen(true); setMsg({ kind: "ok", text: t(lang, "formChanged") }); onChanged?.(f); };

  async function upload(f: File) {
    setBusy(true); setMsg(null);
    try {
      done(await api<FormInfo>("/api/forms/official", {
        method: "POST", body: f, headers: { "Content-Type": "application/pdf", "X-Filename": f.name },
      }));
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
    <section className="mb-6 rounded-2xl border bg-white p-4" data-testid="official-form">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h3 className="font-bold">{t(lang, "officialForm")}</h3>
          <p className="text-sm text-slate-600">
            {info.source.filename ?? "—"}{" "}
            <span className={`rounded px-1.5 py-0.5 text-xs ${info.uploaded ? "bg-emerald-100 text-emerald-900" : "bg-slate-100 text-slate-700"}`}>
              {info.uploaded ? t(lang, "uploadedBadge") : t(lang, "bundled")}
            </span>
          </p>
          <p className="text-sm text-slate-600" data-testid="questions-read">
            {t(lang, "questionsRead", { n: info.questions.length, pages: formPages })}
            {info.scoring.high_risk_above != null ? ` · score > ${info.scoring.high_risk_above} = high risk` : ""}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <input ref={file} type="file" accept="application/pdf,.pdf" className="hidden" data-testid="pdf-input"
            onChange={(e) => { const f = e.target.files?.[0]; if (f) void upload(f); }} />
          <button disabled={busy} onClick={() => file.current?.click()}
            className="min-h-12 rounded-xl bg-blue-700 px-4 text-sm font-semibold text-white disabled:opacity-50">
            {busy ? t(lang, "uploading") : t(lang, "uploadPdf")}
          </button>
          {info.uploaded && (
            <button disabled={busy} onClick={() => void reset()} className="min-h-12 rounded-xl border px-3 text-sm">
              {t(lang, "resetForm")}
            </button>
          )}
        </div>
      </div>
      <p className="mt-2 text-xs text-slate-500">{t(lang, "officialFormHelp")}</p>
      {msg && (
        <p role="status" className={`mt-2 rounded-lg px-3 py-2 text-sm ${msg.kind === "ok" ? "bg-emerald-50 text-emerald-900" : "bg-red-50 text-red-800"}`}>
          {msg.text}
        </p>
      )}
      {info.warnings.length > 0 && (
        <ul className="mt-2 list-disc pl-5 text-xs text-amber-800">{info.warnings.map((w) => <li key={w}>{w}</li>)}</ul>
      )}
      <div className="mt-3 flex flex-wrap gap-2 text-sm">
        {(["template", "sample", "overlay", "grid"] as const).map((k) => (
          <a key={k} href={pdfLink(k, info.version)} target="_blank" rel="noreferrer"
            className="flex min-h-10 items-center rounded-lg border px-3 font-semibold text-blue-800 hover:bg-blue-50">
            {t(lang, k === "template" ? "viewOfficial" : k === "sample" ? "sampleFill" : k)}
          </a>
        ))}
        <button onClick={() => setOpen(!open)} className="min-h-10 rounded-lg border px-3 font-semibold" aria-expanded={open}>
          {open ? "▾" : "▸"} {info.questions.length}
        </button>
      </div>
      {open && (
        <div className="mt-3 max-h-[28rem] overflow-y-auto rounded-xl border" data-testid="question-list">
          {sections.map(([sec, qs]) => (
            <div key={sec}>
              <div className="sticky top-0 bg-slate-100 px-3 py-1.5 text-xs font-bold uppercase tracking-wide text-slate-600">{sec}</div>
              <ol className="divide-y">
                {qs.map((q) => (
                  <li key={q.id} className="px-3 py-2 text-sm">
                    <div className="flex flex-wrap items-baseline gap-x-2">
                      <span className="font-semibold">{q.label}</span>
                      <span className="text-xs text-slate-400">{q.type} · {t(lang, "pageN", { n: q.page })}</span>
                      {q.applies_if && <span className="rounded bg-pink-50 px-1.5 text-xs text-pink-800">{t(lang, "onlyIfFemale")}</span>}
                      {q.generated && <span className="rounded bg-amber-100 px-1.5 text-xs text-amber-900">{t(lang, "newQuestion")}</span>}
                    </div>
                    {q.prompt[lang] && <div className="text-xs text-slate-600">🗣 {q.prompt[lang]}</div>}
                    {q.options.length > 0 && (
                      <div className="mt-1 flex flex-wrap gap-1">
                        {q.options.map((o) => (
                          <span key={o.label} className={`rounded border px-1.5 text-xs ${o.on_pdf ? "" : "border-dashed text-slate-400"}`}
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
