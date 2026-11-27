import { useEffect, useState } from "react";
import { api, pdfUrl } from "../lib/api";
import { t, type Lang } from "../lib/i18n";
import { OfficialForm } from "./OfficialForm";

interface Row { id: string; status: string; flags: string[]; name: string | null; asha: string; score: number; created_at: string; locked: boolean }

export function Supervisor({ lang }: { lang: Lang }) {
  const [rows, setRows] = useState<Row[]>([]);
  const [flagged, setFlagged] = useState(true);
  const [audit, setAudit] = useState<any[]>([]);
  useEffect(() => {
    void api<Row[]>(`/api/records?flagged=${flagged}`).then(setRows).catch(() => setRows([]));
    void api<any[]>("/api/audit").then(setAudit).catch(() => setAudit([]));
  }, [flagged]);
  return (
    <section className="jw-fade mx-auto grid w-full max-w-6xl items-start gap-5 px-4 py-5 lg:grid-cols-2 lg:gap-6 lg:px-6">
      <OfficialForm lang={lang} />
      <div className="flex min-w-0 flex-col gap-5">
        <div className="jw-card p-5">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <h2 className="jw-serif text-xl font-medium">{t(lang, "supervisor")}</h2>
            <button onClick={() => setFlagged(!flagged)} className="jw-btn jw-ghost min-h-11 text-sm">
              {flagged ? t(lang, "showAll") : t(lang, "onlyFlagged")}
            </button>
          </div>
          {rows.length === 0 ? <p className="text-muted">{t(lang, "noRecords")}</p> : (
            <ul className="flex flex-col gap-2">
              {rows.map((r) => (
                <li key={r.id} className="rounded-2xl border-[1.5px] border-line bg-card p-3">
                  <div className="flex items-center justify-between gap-3">
                    <div className="min-w-0">
                      <div className="font-semibold">{r.name || "—"} <span className="text-xs font-normal text-muted">#{r.id.slice(0, 8)}</span></div>
                      <div className="text-xs text-muted">{r.asha} · {new Date(r.created_at).toLocaleString()} · {r.status} · {t(lang, "scoreN", { n: r.score })}</div>
                    </div>
                    <a className="jw-btn jw-primary min-h-11 shrink-0 text-sm" href={pdfUrl(r.id, Date.now(), lang)} target="_blank" rel="noreferrer">{t(lang, "open")}</a>
                  </div>
                  {r.flags.length > 0 && (
                    <div className="mt-2 flex flex-wrap gap-1">
                      {r.flags.map((f) => <span key={f} className="jw-tag bg-rv text-rv-ink">{f}</span>)}
                    </div>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
        <div className="jw-card p-5">
          <h3 className="jw-serif mb-2 text-lg font-medium">{t(lang, "auditLog")}</h3>
          <div className="max-h-64 overflow-y-auto rounded-xl border-[1.5px] border-line bg-card text-xs">
            {audit.map((a) => (
              <div key={a.id} className="border-b border-line px-3 py-1.5 last:border-0">
                <span className="font-mono text-muted">{new Date(a.created_at).toLocaleString()}</span> · {t(lang, "user")} {a.user_id ?? "-"} · <b>{a.action}</b>
                {a.record_id ? ` · #${String(a.record_id).slice(0, 8)}` : ""}
              </div>
            ))}
          </div>
        </div>
      </div>
    </section>
  );
}
