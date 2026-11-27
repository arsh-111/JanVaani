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
    <section className="mx-auto max-w-3xl p-4">
      <OfficialForm lang={lang} />
      <div className="mb-3 flex items-center justify-between">
        <h2 className="text-lg font-bold">{t(lang, "supervisor")}</h2>
        <button onClick={() => setFlagged(!flagged)} className="min-h-12 rounded-xl border px-4 text-sm font-semibold">
          {flagged ? t(lang, "showAll") : t(lang, "onlyFlagged")}
        </button>
      </div>
      {rows.length === 0 ? <p className="text-slate-500">{t(lang, "noRecords")}</p> : (
        <ul className="flex flex-col gap-2">
          {rows.map((r) => (
            <li key={r.id} className="rounded-xl border bg-white p-3">
              <div className="flex items-center justify-between">
                <div>
                  <div className="font-semibold">{r.name || "—"} <span className="text-xs text-slate-400">#{r.id.slice(0, 8)}</span></div>
                  <div className="text-xs text-slate-500">{r.asha} · {new Date(r.created_at).toLocaleString()} · {r.status} · score {r.score}</div>
                </div>
                <a className="min-h-12 flex items-center rounded-xl bg-slate-800 px-3 text-sm font-semibold text-white" href={pdfUrl(r.id, Date.now(), lang)} target="_blank" rel="noreferrer">{t(lang, "open")}</a>
              </div>
              <div className="mt-1 flex flex-wrap gap-1">
                {r.flags.map((f) => <span key={f} className="rounded bg-amber-100 px-2 py-0.5 text-xs text-amber-900">{f}</span>)}
              </div>
            </li>
          ))}
        </ul>
      )}
      <h3 className="mt-6 mb-2 font-semibold">Audit log</h3>
      <div className="max-h-64 overflow-y-auto rounded-xl border bg-white text-xs">
        {audit.map((a) => (
          <div key={a.id} className="border-b px-3 py-1.5">
            <span className="font-mono text-slate-400">{new Date(a.created_at).toLocaleString()}</span> · user {a.user_id ?? "-"} · <b>{a.action}</b>
            {a.record_id ? ` · #${String(a.record_id).slice(0, 8)}` : ""}
          </div>
        ))}
      </div>
    </section>
  );
}
