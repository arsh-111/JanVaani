import { useEffect, useState } from "react";
import { api, ApiError, pdfUrl } from "../lib/api";
import { t, type Lang } from "../lib/i18n";
import { ConfidenceBadge } from "./Conversation";
import type { Issue, Score } from "../lib/sessionMachine";

interface Item {
  field_id: string; section: string; label: string; type: string; value: unknown; display: string; transcript: string;
  confidence: number | null; status: string; method: string | null; sensitive: boolean;
  options: { value: string; label: string }[];
}
interface RecordView {
  id: string; locked: boolean; items: Item[]; issues: Issue[]; flags: string[]; score: Score & { symptom_yes: string[] };
  warnings: { field_id: string; message: string }[]; patch_errors?: Issue[];
}

const ACTION_TEXT: Record<string, Record<Lang, string>> = {
  risk_high: { en: "Score above 4: may be at risk; prioritise for the weekly NCD day.", hi: "स्कोर 4 से अधिक: साप्ताहिक एनसीडी दिवस के लिए प्राथमिकता दें।", mr: "गुण 4 पेक्षा जास्त: साप्ताहिक एनसीडी दिवसासाठी प्राधान्य द्या." },
  refer_mo: { en: "Refer to the nearest facility with a Medical Officer.", hi: "निकटतम चिकित्सा अधिकारी वाली सुविधा में रेफ़र करें।", mr: "वैद्यकीय अधिकारी असलेल्या जवळच्या केंद्रात संदर्भित करा." },
  tb_sputum: { en: "Sputum sample collection and transport to nearest TB testing centre.", hi: "बलगम का नमूना लेकर निकटतम टीबी जाँच केंद्र भेजें।", mr: "थुंकीचा नमुना जवळच्या क्षयरोग तपासणी केंद्रात पाठवा." },
  tb_tracing: { en: "Tracing of all family members by ANM/MPW.", hi: "एएनएम/एमपीडब्ल्यू द्वारा परिवार के सभी सदस्यों की ट्रेसिंग।", mr: "एएनएम/एमपीडब्ल्यूमार्फत कुटुंबातील सर्व सदस्यांचा शोध." },
};

function mask(item: Item): string {
  if (item.sensitive && typeof item.value === "string" && item.value.length > 4) return "XXXX-XXXX-" + item.value.slice(-4);
  return item.display || "—";
}

export function ReviewModal({ recordId, lang, onClose, onPdf, onSubmitted }: {
  recordId: string; lang: Lang; onClose: () => void; onPdf: () => void; onSubmitted: () => void;
}) {
  const [rec, setRec] = useState<RecordView | null>(null);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState<Record<string, unknown>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = () => api<RecordView>(`/api/records/${recordId}?lang=${lang}`).then(setRec).catch((e) => setError(String(e.message)));
  useEffect(() => { void load(); }, [recordId, lang]);

  const save = async () => {
    setBusy(true); setError(null);
    try {
      const r = await api<RecordView>(`/api/records/${recordId}`, { method: "PATCH", json: { answers: draft, lang } });
      setRec(r); setDraft({});
      if (r.patch_errors?.length) setError(r.patch_errors.map((e) => e.message).join("; "));
      else setEditing(false);
      onPdf();
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  };
  const submit = async () => {
    setBusy(true); setError(null);
    try {
      const r = await api<RecordView>(`/api/records/${recordId}/submit`, { method: "POST" });
      setRec(r); onSubmitted();
    } catch (e) {
      const d = e instanceof ApiError ? e.detail : null;
      setError(d?.issues ? d.issues.map((i: Issue) => i.message).join("; ") : (e as Error).message);
    } finally { setBusy(false); }
  };

  const issuesBy = new Map((rec?.issues ?? []).map((i) => [i.field_id, i]));
  return (
    <div className="fixed inset-0 z-50 flex items-stretch sm:items-center justify-center bg-slate-900/60 sm:p-4" role="dialog" aria-modal="true" aria-label={t(lang, "review")}>
      <div className="flex max-h-full w-full max-w-4xl flex-col bg-white sm:rounded-2xl shadow-2xl">
        <div className="flex items-center justify-between border-b px-4 py-3">
          <h2 className="text-lg font-bold">{t(lang, "review")}</h2>
          <button onClick={onClose} className="min-h-12 min-w-12 text-2xl text-slate-500" aria-label={t(lang, "close")}>×</button>
        </div>
        {!rec ? <p className="p-6">…</p> : (
          <div className="overflow-y-auto px-4 py-3">
            <div className="mb-3 grid gap-2 sm:grid-cols-2">
              <div className={`rounded-xl p-3 ${rec.score.high_risk ? "bg-rose-50 border border-rose-200" : "bg-emerald-50 border border-emerald-200"}`}>
                <div className="text-sm text-slate-600">{t(lang, "score")}</div>
                <div className="text-3xl font-bold" data-testid="score-total">{rec.score.total}</div>
              </div>
              <div className="rounded-xl border border-slate-200 p-3 text-sm">
                <div className="font-semibold">{t(lang, "actions")}</div>
                {rec.score.actions.length === 0 ? <p className="text-slate-500">—</p> :
                  <ul className="list-disc pl-5">{rec.score.actions.map((a) => <li key={a}>{ACTION_TEXT[a]?.[lang] ?? a}</li>)}</ul>}
              </div>
            </div>
            {rec.warnings.map((w) => <p key={w.field_id} className="mb-2 rounded-lg bg-amber-50 p-2 text-sm text-amber-900">⚠ {t(lang, "warnOutside")}</p>)}
            {rec.issues.length > 0 && (
              <div className="mb-3 rounded-lg border border-rose-200 bg-rose-50 p-3 text-sm text-rose-900">
                <b>{t(lang, "issues")}:</b> {rec.issues.map((i) => i.message).join("; ")}
              </div>
            )}
            <table className="w-full text-sm">
              <thead className="sticky top-0 bg-white text-left text-xs uppercase text-slate-500">
                <tr><th className="py-2">{t(lang, "field")}</th><th className="hidden sm:table-cell">{t(lang, "heard")}</th><th>{t(lang, "value")}</th><th>{t(lang, "confidence")}</th></tr>
              </thead>
              <tbody>
                {rec.items.map((it) => {
                  const issue = issuesBy.get(it.field_id);
                  const flag = ["manual", "manual_pending", "needs_review", "skipped_by_worker", "edited"].includes(it.status) ? it.status : null;
                  return (
                    <tr key={it.field_id} className={`border-t align-top ${issue ? "bg-rose-50" : ""}`}>
                      <td className="py-2 pr-2"><span className="text-[10px] text-slate-400">{it.section}</span><div>{it.label}</div></td>
                      <td className="hidden sm:table-cell py-2 pr-2 text-slate-500 italic">{it.transcript}</td>
                      <td className="py-2 pr-2">
                        {editing && !rec.locked ? <Editor item={it} value={it.field_id in draft ? draft[it.field_id] : it.value}
                          onChange={(v) => setDraft({ ...draft, [it.field_id]: v })} /> : <span className="font-medium">{mask(it)}</span>}
                        {flag && <span className="ml-1 rounded bg-slate-200 px-1 text-[10px]">{flag}</span>}
                        {issue && <div className="text-xs text-rose-700">{issue.message}</div>}
                      </td>
                      <td className="py-2"><ConfidenceBadge value={it.confidence} /></td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
        {error && <p className="mx-4 mb-2 rounded bg-rose-100 p-2 text-sm text-rose-900" role="alert">{error}</p>}
        <div className="grid grid-cols-3 gap-2 border-t p-3">
          {rec?.locked ? (
            <>
              <p className="col-span-2 self-center text-sm font-semibold text-emerald-700">{t(lang, "submitted")}</p>
              <a href={pdfUrl(recordId, Date.now(), lang)} download={`cbac-${recordId.slice(0, 8)}.pdf`}
                className="flex min-h-12 items-center justify-center rounded-xl bg-emerald-700 font-semibold text-white">{t(lang, "download")}</a>
            </>
          ) : (
            <>
              {editing ? <button disabled={busy} onClick={save} className="min-h-12 rounded-xl bg-sky-700 font-semibold text-white">{t(lang, "save")}</button>
                : <button onClick={() => setEditing(true)} className="min-h-12 rounded-xl border-2 border-sky-700 font-semibold text-sky-800">{t(lang, "modify")}</button>}
              <button onClick={onPdf} className="min-h-12 rounded-xl border border-slate-300 font-semibold">{t(lang, "regenerate")}</button>
              <button disabled={busy || editing || (rec?.issues.length ?? 1) > 0} onClick={submit}
                className="min-h-12 rounded-xl bg-emerald-700 font-semibold text-white disabled:opacity-40">{t(lang, "submit")}</button>
            </>
          )}
        </div>
      </div>
    </div>
  );
}

function Editor({ item, value, onChange }: { item: Item; value: unknown; onChange: (v: unknown) => void }) {
  const cls = "min-h-12 w-full rounded-lg border border-slate-300 px-2";
  if (item.type === "choice" || item.type === "yesno") {
    return (
      <select className={cls} value={(value as string) ?? ""} onChange={(e) => onChange(e.target.value || null)} aria-label={item.label}>
        <option value="">—</option>
        {item.options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
      </select>
    );
  }
  if (item.type === "multi") {
    const arr = (value as string[]) ?? [];
    return (
      <div className="flex flex-col">
        {item.options.map((o) => (
          <label key={o.value} className="flex min-h-10 items-center gap-2">
            <input type="checkbox" checked={arr.includes(o.value)} onChange={(e) => onChange(e.target.checked ? [...arr, o.value] : arr.filter((x) => x !== o.value))} />
            {o.label}
          </label>
        ))}
      </div>
    );
  }
  return <input className={cls} aria-label={item.label} type={item.type === "date" ? "date" : "text"}
    inputMode={["int", "number", "phone"].includes(item.type) ? "numeric" : "text"}
    value={value == null ? "" : String(value)} onChange={(e) => onChange(e.target.value)} />;
}
