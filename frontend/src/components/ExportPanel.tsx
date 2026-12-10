import { useEffect, useState } from "react";
import { api, ApiError, download } from "../lib/api";
import { t, type Lang } from "../lib/i18n";
import type { LibraryForm } from "./FormLibrary";

export const EXPORT_FORMATS = [
  { id: "json", label: "JSON" }, { id: "csv", label: "CSV + codebook" },
  { id: "fhir", label: "FHIR R4" }, { id: "abdm", label: "ABDM (NRCeS)" },
] as const;

/** Supervisor: download submitted, shared records in a standard format (the server skips everything else and logs it). */
export function ExportPanel({ lang }: { lang: Lang }) {
  const [forms, setForms] = useState<LibraryForm[]>([]);
  const [fmt, setFmt] = useState("json");
  const [formId, setFormId] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  useEffect(() => { void api<LibraryForm[]>("/api/forms").then(setForms).catch(() => setForms([])); }, []);

  const go = async () => {
    setBusy(true); setMsg(null);
    const q = new URLSearchParams({ format: fmt, ...(formId && { form_id: formId }), ...(from && { from }), ...(to && { to }) });
    try { await download(`/api/exports?${q}`); setMsg({ ok: true, text: t(lang, "exportDone") }); }
    catch (e) { setMsg({ ok: false, text: e instanceof ApiError ? e.message : String(e) }); }
    finally { setBusy(false); }
  };
  const field = "flex flex-col gap-1 text-xs font-semibold";
  return (
    <section className="jw-card p-4" data-testid="export-panel">
      <h3 className="jw-serif text-xl font-medium">{t(lang, "exportTitle")}</h3>
      <p className="mt-1 text-sm text-muted">{t(lang, "exportHelp")}</p>
      <div className="mt-3 grid gap-2 sm:grid-cols-2">
        <label className={field}>{t(lang, "exportFormat")}
          <select className="jw-input min-h-11 text-sm" value={fmt} onChange={(e) => setFmt(e.target.value)} data-testid="export-format">
            {EXPORT_FORMATS.map((f) => <option key={f.id} value={f.id}>{f.label}</option>)}
          </select>
        </label>
        <label className={field}>{t(lang, "exportForm")}
          <select className="jw-input min-h-11 text-sm" value={formId} onChange={(e) => setFormId(e.target.value)} data-testid="export-form">
            <option value="">{t(lang, "exportAllForms")}</option>
            {forms.map((f) => <option key={f.form_id} value={f.form_id}>{f.title[lang] ?? f.title.en ?? f.form_id}</option>)}
          </select>
        </label>
        <label className={field}>{t(lang, "exportFrom")}
          <input type="date" className="jw-input min-h-11 text-sm" value={from} onChange={(e) => setFrom(e.target.value)} />
        </label>
        <label className={field}>{t(lang, "exportTo")}
          <input type="date" className="jw-input min-h-11 text-sm" value={to} onChange={(e) => setTo(e.target.value)} />
        </label>
      </div>
      <button type="button" disabled={busy} onClick={() => void go()} className="jw-btn jw-primary mt-3 min-h-11 text-sm" data-testid="export-go">
        {t(lang, "exportDownload")}
      </button>
      {msg && <p role={msg.ok ? "status" : "alert"} className={`mt-2 rounded-xl px-3 py-2 text-sm ${msg.ok ? "bg-ok text-ok-ink" : "bg-bad text-bad-ink"}`}>{msg.text}</p>}
    </section>
  );
}
