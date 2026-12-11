import { useEffect, useState } from "react";
import { api, ApiError, download } from "../lib/api";
import { t, type Lang } from "../lib/i18n";
import type { LibraryForm } from "./FormLibrary";

interface ExportLog { id: number; user_id: number | null; record_id: string | null; created_at: string;
  detail: { format?: string; records?: number; skipped?: Record<string, number>; form_id?: string | null } | null }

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
  const [log, setLog] = useState<ExportLog[]>([]);
  const loadLog = () => void api<ExportLog[]>("/api/exports/log").then(setLog).catch(() => setLog([]));
  useEffect(() => { void api<LibraryForm[]>("/api/forms").then(setForms).catch(() => setForms([])); loadLog(); }, []);

  const go = async () => {
    setBusy(true); setMsg(null);
    const q = new URLSearchParams({ format: fmt, ...(formId && { form_id: formId }), ...(from && { from }), ...(to && { to }) });
    try { await download(`/api/exports?${q}`); setMsg({ ok: true, text: t(lang, "exportDone") }); }
    catch (e) { setMsg({ ok: false, text: e instanceof ApiError ? e.message : String(e) }); }
    finally { setBusy(false); loadLog(); }
  };
  const field = "flex flex-col gap-1 text-xs font-semibold";
  const fmtName = (id?: string) => EXPORT_FORMATS.find((f) => f.id === id)?.label ?? id ?? "";
  return (
    <section className="flex flex-col gap-5" data-testid="export-panel">
      <div className="jw-card p-5">
        <div className="grid items-end gap-3 sm:grid-cols-2 xl:grid-cols-[repeat(4,minmax(0,1fr))_auto]">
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
          <button type="button" disabled={busy} onClick={() => void go()} className="jw-btn jw-primary min-h-11 text-sm" data-testid="export-go">
            {t(lang, "exportDownload")}
          </button>
        </div>
        {msg && <p role={msg.ok ? "status" : "alert"} className={`mt-3 rounded-xl px-3 py-2 text-sm ${msg.ok ? "bg-ok text-ok-ink" : "bg-bad text-bad-ink"}`}>{msg.text}</p>}
      </div>

      <div className="jw-card p-5">
        <h3 className="jw-serif text-xl font-medium">{t(lang, "recentExports")}</h3>
        {log.length === 0 ? <p className="mt-2 text-sm text-muted">{t(lang, "noExports")}</p> : (
          <ol className="mt-3 max-h-[50vh] divide-y divide-line overflow-y-auto text-sm" data-testid="export-log">
            {log.map((e) => {
              const skipped = Object.values(e.detail?.skipped ?? {}).reduce((a, b) => a + b, 0);
              return (
                <li key={e.id} className="grid gap-x-4 py-2.5 sm:grid-cols-[11rem_8rem_minmax(0,1fr)]" data-testid="export-log-row">
                  <span className="font-mono text-xs text-muted sm:text-sm">{new Date(e.created_at).toLocaleString()}</span>
                  <span className="font-semibold">{fmtName(e.detail?.format)}</span>
                  <span className="text-muted">
                    {e.record_id ? `#${e.record_id.slice(0, 8)}` : t(lang, "exportRecordsN", { n: e.detail?.records ?? 0 })}
                    {skipped > 0 && ` · ${t(lang, "exportSkippedN", { n: skipped })}`} · {t(lang, "user")} {e.user_id ?? "-"}
                  </span>
                </li>
              );
            })}
          </ol>
        )}
      </div>
    </section>
  );
}
