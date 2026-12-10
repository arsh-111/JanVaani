import { useEffect, useState } from "react";
import { api, pdfUrl } from "../lib/api";
import { t, type Key, type Lang } from "../lib/i18n";
import { AshaEmails } from "./AshaEmails";
import { ExportPanel } from "./ExportPanel";
import { FormLibrary } from "./FormLibrary";
import { SpeechStatus } from "./SpeechStatus";
import { authError } from "../lib/password";
import { Panel } from "./Panel";
import { SupervisorReview } from "./SupervisorReview";

interface Row {
  id: string; status: string; flags: string[]; name: string | null; asha: string; score: number | null; created_at: string;
  locked: boolean; to_review?: number; draft?: boolean;
}
type View = "review" | "all" | "drafts";

export function Supervisor({ lang }: { lang: Lang }) {
  const [rows, setRows] = useState<Row[]>([]);
  const [view, setView] = useState<View>("review");
  const [audit, setAudit] = useState<any[]>([]);
  const [open, setOpen] = useState<Row | null>(null);
  const [removing, setRemoving] = useState<Row | null>(null);
  const [removeError, setRemoveError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const confirmRemove = async () => {
    if (!removing) return;
    setBusy(true); setRemoveError(null);
    try {
      await api(`/api/records/${removing.id}`, { method: "DELETE" });
      setRemoving(null);
      load();
    } catch (e) { setRemoveError(authError(lang, e)); } finally { setBusy(false); }
  };
  const load = () => {
    void api<Row[]>(`/api/records?view=${view}`).then(setRows).catch(() => setRows([]));
    void api<any[]>("/api/audit").then(setAudit).catch(() => setAudit([]));
  };
  useEffect(load, [view]); // eslint-disable-line react-hooks/exhaustive-deps
  // backend codes (statuses, flags) shown in the screen language; unknown codes as they are
  const known = (prefix: string, v: string) => { const k = `${prefix}${v}` as Key; const s = t(lang, k); return s === k ? v : s; };
  return (
    <section className="jw-fade mx-auto grid w-full max-w-6xl items-start gap-5 px-4 py-5 lg:grid-cols-2 lg:gap-6 lg:px-6">
      <div className="flex min-w-0 flex-col gap-5">
        <SpeechStatus lang={lang} />
        <AshaEmails lang={lang} />
        <FormLibrary lang={lang} />
        <ExportPanel lang={lang} />
      </div>
      <div className="flex min-w-0 flex-col gap-5">
        <div className="jw-card p-5">
          <h2 className="jw-serif mb-3 text-xl font-medium">{t(lang, "supervisor")}</h2>
          <div className="mb-3 grid grid-cols-3 gap-1 rounded-2xl border-[1.5px] border-line p-1" role="tablist" data-testid="record-views">
            {(["review", "all", "drafts"] as View[]).map((v) => (
              <button key={v} role="tab" aria-selected={view === v} onClick={() => setView(v)} data-testid={`view-${v}`}
                className={`min-h-11 rounded-xl px-2 text-sm font-semibold ${view === v ? "bg-primary text-on-primary" : "text-ink hover:bg-bg"}`}>
                {t(lang, v === "review" ? "tabReview" : v === "all" ? "tabAll" : "tabDrafts")}
              </button>
            ))}
          </div>
          {rows.length === 0 ? <p className="text-muted">{t(lang, "noRecords")}</p> : (
            <ul className="flex flex-col gap-2">
              {rows.map((r) => (
                <li key={r.id} className="rounded-2xl border-[1.5px] border-line bg-surface p-3" data-testid="record-row">
                  <div className="flex items-center justify-between gap-3">
                    <div className="min-w-0">
                      <div className="font-semibold">{r.name || "—"} <span className="text-xs font-normal text-muted">#{r.id.slice(0, 8)}</span></div>
                      <div className="text-xs text-muted">
                        {t(lang, "byAsha", { name: r.asha })} · {new Date(r.created_at).toLocaleString()} · {known("rs_", r.status)}{r.score != null && <> · {t(lang, "scoreN", { n: r.score })}</>}
                      </div>
                    </div>
                    <div className="flex shrink-0 flex-wrap justify-end gap-2">
                      {!!r.to_review && (
                        <button onClick={() => setOpen(r)} data-testid="open-review-record" className="jw-btn jw-primary min-h-11 text-sm">{t(lang, "reviewBtn")}</button>
                      )}
                      <a className={`jw-btn min-h-11 text-sm ${r.to_review ? "jw-ghost" : "jw-primary"}`} href={pdfUrl(r.id, Date.now(), lang)}
                        target="_blank" rel="noreferrer">{t(lang, "open")}</a>
                      <button onClick={() => { setRemoveError(null); setRemoving(r); }} data-testid="remove-record"
                        aria-label={`${t(lang, "remove")} ${r.name || "#" + r.id.slice(0, 8)}`}
                        className="jw-btn min-h-11 border-[1.5px] border-bad text-sm text-bad-ink hover:bg-bad">{t(lang, "remove")}</button>
                    </div>
                  </div>
                  <div className="mt-2 flex flex-wrap gap-1">
                    {!!r.to_review && <span className="jw-tag bg-rv text-rv-ink" data-testid="to-review">{t(lang, "toReview", { n: r.to_review })}</span>}
                    {r.flags.map((f) => <span key={f} className="jw-tag bg-line text-ink">{known("fl_", f)}</span>)}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
        <div className="jw-card p-5">
          <h3 className="jw-serif mb-2 text-lg font-medium">{t(lang, "auditLog")}</h3>
          <div className="max-h-64 overflow-y-auto rounded-xl border-[1.5px] border-line bg-surface text-xs">
            {audit.map((a) => (
              <div key={a.id} className="border-b border-line px-3 py-1.5 last:border-0">
                <span className="font-mono text-muted">{new Date(a.created_at).toLocaleString()}</span> · {t(lang, "user")} {a.user_id ?? "-"} · <b>{a.action}</b>
                {a.record_id ? ` · #${String(a.record_id).slice(0, 8)}` : ""}
              </div>
            ))}
          </div>
        </div>
      </div>
      {removing && (
        <Panel label={t(lang, "removeTitle")} onClose={() => setRemoving(null)} width="max-w-md" testId="remove-dialog">
          <div className="flex flex-col gap-4 p-6">
            <h2 className="jw-serif text-2xl font-medium">{t(lang, "removeTitle")}</h2>
            <p className="text-ink">{t(lang, "removeBody", { name: removing.name ? ` (${removing.name})` : ` (#${removing.id.slice(0, 8)})` })}</p>
            {removeError && <p className="rounded-xl bg-bad px-3 py-2 text-sm text-bad-ink" role="alert">{removeError}</p>}
            <div className="grid gap-2 sm:grid-cols-2">
              <button onClick={() => setRemoving(null)} data-autofocus data-testid="cancel-remove" className="jw-btn jw-ghost min-h-12">{t(lang, "cancel")}</button>
              <button disabled={busy} onClick={() => void confirmRemove()} data-testid="confirm-remove"
                className="jw-btn min-h-12 bg-bad-ink text-white hover:opacity-90">{t(lang, "removeConfirm")}</button>
            </div>
          </div>
        </Panel>
      )}
      {open && (
        <SupervisorReview recordId={open.id} title={open.name || `#${open.id.slice(0, 8)}`} lang={lang}
          onClose={() => { setOpen(null); load(); }} onChanged={load} />
      )}
    </section>
  );
}
