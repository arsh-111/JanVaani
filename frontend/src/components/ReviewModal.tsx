import { useEffect, useState } from "react";
import { api, ApiError, pdfUrl } from "../lib/api";
import { t, type Key, type Lang } from "../lib/i18n";
import { ConfidenceBadge } from "./Conversation";
import { Panel, PanelHeader } from "./Panel";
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

export function mask(item: Pick<Item, "sensitive" | "value" | "display">): string {
  if (item.sensitive && typeof item.value === "string" && item.value.length > 4) return "XXXX-XXXX-" + item.value.slice(-4);
  return item.display || "—";
}

export function ReviewModal({ recordId, lang, onClose, onPdf, onSubmitted, onDownloaded, onResume }: {
  recordId: string; lang: Lang; onClose: () => void; onPdf: () => void; onSubmitted: () => void;
  /** shown while questions are still open (stopped early): close the review and continue the interview */
  onResume?: () => void;
  /** after "Download PDF" on a submitted record: the browser has the file, go back to the start screen */
  onDownloaded?: () => void;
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
    <Panel label={t(lang, "review")} onClose={onClose} width="max-w-4xl" testId="review-modal">
        <PanelHeader title={t(lang, "review")} onClose={onClose} closeLabel={t(lang, "close")} />
        {!rec ? <p className="p-6 text-muted">…</p> : (
          <div className="overflow-y-auto px-5 py-4">
            <div className="mb-3 grid gap-2 sm:grid-cols-2">
              <div className={`rounded-2xl p-4 ${rec.score.high_risk ? "bg-bad text-bad-ink" : "bg-ok text-ok-ink"}`}>
                <div className="text-sm font-semibold">{t(lang, "score")}</div>
                <div className="jw-serif text-4xl font-bold" data-testid="score-total">{rec.score.total}</div>
              </div>
              <div className="rounded-2xl border-[1.5px] border-line p-4 text-sm">
                <div className="font-semibold">{t(lang, "actions")}</div>
                {rec.score.actions.length === 0 ? <p className="text-muted">—</p> :
                  <ul className="list-disc pl-5">{rec.score.actions.map((a) => <li key={a}>{ACTION_TEXT[a]?.[lang] ?? a}</li>)}</ul>}
              </div>
            </div>
            {rec.warnings.map((w) => <p key={w.field_id} className="mb-2 rounded-xl bg-rv px-3 py-2 text-sm text-rv-ink">⚠ {t(lang, "warnOutside")}</p>)}
            {rec.issues.length > 0 && (
              <div className="mb-3 rounded-xl bg-bad px-3 py-2 text-sm text-bad-ink">
                <b>{t(lang, "issues")}:</b> {rec.issues.map((i) => i.message).join("; ")}
              </div>
            )}
            <table className="w-full text-sm">
              <thead className="sticky top-0 bg-surface text-left text-[11px] uppercase tracking-wide text-muted">
                <tr><th className="py-2">{t(lang, "field")}</th><th className="hidden sm:table-cell">{t(lang, "heard")}</th><th>{t(lang, "value")}</th><th>{t(lang, "confidence")}</th></tr>
              </thead>
              <tbody>
                {rec.items.map((it) => {
                  const issue = issuesBy.get(it.field_id);
                  const flag = ["manual", "manual_pending", "needs_review", "skipped_by_worker", "edited"].includes(it.status) ? it.status : null;
                  return (
                    <tr key={it.field_id} className={`border-t border-line align-top ${issue ? "bg-bad/50" : ""}`}>
                      <td className="py-2 pr-2"><span className="text-[10px] text-muted">{it.section}</span><div>{it.label}</div></td>
                      <td className="hidden sm:table-cell py-2 pr-2 text-muted italic">{it.transcript}</td>
                      <td className="py-2 pr-2">
                        {editing && !rec.locked ? <Editor item={it} value={it.field_id in draft ? draft[it.field_id] : it.value}
                          onChange={(v) => setDraft({ ...draft, [it.field_id]: v })} /> : <span className="font-medium">{mask(it)}</span>}
                        {flag && <span className={`jw-tag ml-1 ${flag === "needs_review" || flag === "manual_pending" ? "bg-rv text-rv-ink" : "bg-line text-ink"}`} data-status={flag}>{t(lang, `st_${flag}` as Key)}</span>}
                        {issue && <div className="text-xs text-bad-ink">{issue.message}</div>}
                      </td>
                      <td className="py-2"><ConfidenceBadge value={it.confidence} lang={lang} /></td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
        {error && <p className="mx-5 mb-2 rounded-xl bg-bad px-3 py-2 text-sm text-bad-ink" role="alert">{error}</p>}
        <div className={`grid grid-cols-1 gap-2 border-t-[1.5px] border-line p-4 ${onResume && !rec?.locked ? "sm:grid-cols-4" : "sm:grid-cols-3"}`}>
          {rec?.locked ? (
            <>
              <p className="self-center text-sm font-semibold text-ok-ink sm:col-span-2">{t(lang, "submitted")}</p>
              <a href={pdfUrl(recordId, Date.now(), lang)} download={`cbac-${recordId.slice(0, 8)}.pdf`} data-testid="download-pdf"
                onClick={() => { if (onDownloaded) setTimeout(onDownloaded, 400); }}
                className="jw-btn jw-primary min-h-12">{t(lang, "download")}</a>
            </>
          ) : (
            <>
              {onResume && (
                <button disabled={busy || editing} onClick={onResume} data-testid="review-resume" className="jw-btn jw-outline min-h-12">
                  <svg viewBox="0 0 24 24" className="h-4 w-4" fill="currentColor" aria-hidden="true"><path d="M8 5v14l11-7z" /></svg>
                  {t(lang, "resume")}
                </button>
              )}
              {editing ? <button disabled={busy} onClick={save} className="jw-btn jw-primary min-h-12">{t(lang, "save")}</button>
                : <button onClick={() => setEditing(true)} className="jw-btn jw-outline min-h-12">{t(lang, "modify")}</button>}
              <button onClick={onPdf} className="jw-btn jw-ghost min-h-12">{t(lang, "regenerate")}</button>
              <button disabled={busy || editing || (rec?.issues.length ?? 1) > 0} onClick={submit}
                className="jw-btn jw-primary min-h-12" data-testid="confirm-save">{t(lang, "submit")}</button>
            </>
          )}
        </div>
    </Panel>
  );
}

export function Editor({ item, value, onChange }: { item: Pick<Item, "type" | "label" | "options">; value: unknown; onChange: (v: unknown) => void }) {
  const cls = "jw-input";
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
            <input type="checkbox" className="h-5 w-5 accent-primary" checked={arr.includes(o.value)} onChange={(e) => onChange(e.target.checked ? [...arr, o.value] : arr.filter((x) => x !== o.value))} />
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
