import { useEffect, useState } from "react";
import { Icon } from "./icons";
import { api, ApiError, download, pdfUrl } from "../lib/api";
import { EXPORT_FORMATS } from "./ExportPanel";
import { t, type Key, type Lang } from "../lib/i18n";
import { ConfidenceBadge } from "./Conversation";
import { Panel, PanelHeader } from "./Panel";
import { Editor, mask } from "./ReviewModal";

export interface ReviewItem {
  field_id: string; section: string; label: string; type: string; value: unknown; display: string; transcript: string;
  confidence: number | null; status: string; sensitive: boolean; options: { value: string; label: string }[];
  needs_look: string | null; reviewed_by: number | null; worker?: boolean;
}
interface RecordView { id: string; status: string; locked: boolean; items: ReviewItem[] }

/** Validation problems cannot simply be confirmed: the answer has to be corrected. */
const MUST_CORRECT = new Set(["missing", "out_of_range", "contradiction", "invalid"]);

/** Supervisor: the answers of one interview that need a look, with what was heard, and Confirm / Correct. */
export function SupervisorReview({ recordId, title, lang, onClose, onChanged }: {
  recordId: string; title: string; lang: Lang; onClose: () => void; onChanged: () => void;
}) {
  const [rec, setRec] = useState<RecordView | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState<unknown>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    void api<RecordView>(`/api/records/${recordId}?lang=${lang}`).then(setRec).catch((e) => setError(String(e.message)));
  }, [recordId, lang]);

  const act = async (fid: string, action: "confirm" | "correct", value?: unknown) => {
    setBusy(true); setError(null);
    try {
      setRec(await api<RecordView>(`/api/records/${recordId}/review`, { method: "POST", json: { field_id: fid, action, value, lang } }));
      setEditing(null);
      onChanged();
    } catch (e) {
      const d = e instanceof ApiError ? e.detail : null;
      setError(d?.issues ? d.issues.map((i: { message: string }) => i.message).join("; ") : (e as Error).message);
    } finally { setBusy(false); }
  };

  const exportAs = async (fmt: string) => {
    setError(null);
    try { await download(`/api/records/${recordId}/export?format=${fmt}`); } catch (e) { setError((e as Error).message); }
  };

  const open = rec?.items.filter((i) => i.needs_look) ?? [];
  return (
    <Panel label={t(lang, "reviewBtn")} onClose={onClose} variant="drawer" width="sm:max-w-[680px]" testId="supervisor-review">
      <PanelHeader title={title} onClose={onClose} closeLabel={t(lang, "close")}
        extra={<a href={pdfUrl(recordId, Date.now(), lang)} target="_blank" rel="noreferrer" className="jw-btn min-h-11 px-3 text-sm text-primary-dark">{t(lang, "open")}<Icon name="external" className="h-4 w-4" /></a>} />
      <div className="flex flex-col gap-3 overflow-y-auto px-5 py-4">
        {!rec ? <p className="text-muted">…</p> : (
          <>
            {rec.status === "submitted" && (
              <div className="flex flex-wrap items-center gap-2 text-sm" data-testid="record-export">
                <span className="font-semibold">{t(lang, "exportTitle")}:</span>
                {EXPORT_FORMATS.map((f) => (
                  <button key={f.id} type="button" onClick={() => void exportAs(f.id)} className="jw-btn jw-ghost min-h-11 px-3 text-sm">{f.label}</button>
                ))}
              </div>
            )}
            {open.length === 0 && <p className="rounded-2xl bg-ok px-4 py-3 text-ok-ink" data-testid="all-reviewed"><Icon name="check" className="mr-1 inline h-4 w-4 align-[-3px]" />{t(lang, "allReviewed")}</p>}
            {error && <p className="rounded-xl bg-bad px-3 py-2 text-sm text-bad-ink" role="alert">{error}</p>}
            {open.map((it) => (
              <div key={it.field_id} className="rounded-2xl border-[1.5px] border-line bg-surface p-4" data-testid="review-item">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="min-w-0">
                    <div className="font-semibold">{it.label}</div>
                    {it.worker && <span className="jw-tag mt-0.5 bg-soft text-ink" data-testid="by-interviewer">{t(lang, "byInterviewer")}</span>}
                    {it.transcript && <div className="mt-0.5 text-sm italic text-muted">{t(lang, "heard")}: “{it.transcript}”</div>}
                  </div>
                  <div className="flex flex-wrap items-center gap-1">
                    {it.needs_look ? <span className="jw-tag bg-rv text-rv-ink" data-testid="look-reason">{t(lang, `why_${it.needs_look}` as Key)}</span>
                      : it.status === "reviewed" ? <span className="jw-tag gap-1 bg-ok text-ok-ink"><Icon name="check" className="h-3.5 w-3.5" />{t(lang, "reviewedTag")}</span> : null}
                    <ConfidenceBadge value={it.confidence} lang={lang} />
                  </div>
                </div>
                {editing === it.field_id ? (
                  <div className="mt-3 flex flex-col gap-2">
                    <Editor item={it} value={draft} onChange={setDraft} />
                    <div className="flex gap-2">
                      <button disabled={busy} onClick={() => act(it.field_id, "correct", draft)} data-testid="save-correction"
                        className="jw-btn jw-primary min-h-11 text-sm">{t(lang, "save")}</button>
                      <button onClick={() => setEditing(null)} className="jw-btn jw-ghost min-h-11 text-sm">{t(lang, "close")}</button>
                    </div>
                  </div>
                ) : (
                  <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
                    <span className="text-lg font-medium" data-testid="item-value">{mask(it)}</span>
                    {it.needs_look && (
                      <div className="flex gap-2">
                        {!MUST_CORRECT.has(it.needs_look) && it.value != null && it.value !== "" && (
                          <button disabled={busy} onClick={() => act(it.field_id, "confirm")} data-testid="confirm-item"
                            className="jw-btn jw-outline min-h-11 text-sm"><Icon name="check" />{t(lang, "confirm")}</button>
                        )}
                        <button onClick={() => { setDraft(it.value); setEditing(it.field_id); }} data-testid="correct-item"
                          className="jw-btn jw-ghost min-h-11 text-sm">{t(lang, "correct")}</button>
                      </div>
                    )}
                  </div>
                )}
              </div>
            ))}
          </>
        )}
      </div>
    </Panel>
  );
}
