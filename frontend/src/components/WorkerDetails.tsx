import { useEffect, useState } from "react";
import { api } from "../lib/api";
import { t, type Lang } from "../lib/i18n";
import { Panel } from "./Panel";

type Texts = Partial<Record<Lang, string>>;
export interface WorkerField {
  field_id: string; label: Texts; type: string; required: boolean; value: unknown;
  profile_key: string | null; can_remember: boolean; options: { value: string; label: Texts }[];
}
export interface WorkerValues { values: Record<string, unknown>; remember: boolean }

/** "Before you start": the interviewer's own details on this form (name, badge, district, date...), filled from
 *  their profile and editable. The family is never asked these. Forms without any go straight on (onDone(null)). */
export function WorkerDetails({ lang, formId, onDone, onCancel }: {
  lang: Lang; formId: string | null; onDone: (v: WorkerValues | null) => void; onCancel: () => void;
}) {
  const [fields, setFields] = useState<WorkerField[] | null>(null);
  const [values, setValues] = useState<Record<string, string>>({});
  const [remember, setRemember] = useState(false);

  useEffect(() => {
    let live = true;
    api<{ fields: WorkerField[] }>(`/api/sessions/worker-details${formId ? `?form_id=${encodeURIComponent(formId)}` : ""}`)
      .then((r) => {
        if (!live) return;
        if (!r.fields.length) return onDone(null);
        setFields(r.fields);
        setValues(Object.fromEntries(r.fields.map((f) => [f.field_id, f.value == null ? "" : String(f.value)])));
      })
      .catch(() => { if (live) onDone(null); }); // older server / offline: the server fills them from the profile
    return () => { live = false; };
  }, [formId]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!fields) return null;
  const label = (x: Texts) => x[lang] ?? x.en ?? "";
  const missing = fields.filter((f) => f.required && !values[f.field_id]?.trim()).length;
  const changedRememberable = fields.some((f) => f.can_remember && values[f.field_id] !== (f.value == null ? "" : String(f.value)));
  return (
    <Panel label={t(lang, "workerTitle")} onClose={onCancel} width="max-w-md" testId="worker-details">
      <form className="flex min-h-0 flex-1 flex-col" onSubmit={(e) => { e.preventDefault(); onDone({ values, remember: remember && changedRememberable }); }}>
        {/* the fields scroll; Continue stays in view however short the screen */}
        <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto p-6 pb-4">
        <div>
          <h2 className="jw-serif text-2xl font-medium">{t(lang, "workerTitle")}</h2>
          <p className="mt-1 text-sm text-muted">{t(lang, "workerHelp")}</p>
        </div>
        {fields.map((f) => (
          <label key={f.field_id} className="flex flex-col gap-1">
            <span className="jw-label">{label(f.label)}{f.required ? " *" : ""}</span>
            {f.options.length ? (
              <select className="jw-input" value={values[f.field_id]} data-testid={`worker-${f.field_id}`}
                onChange={(e) => setValues({ ...values, [f.field_id]: e.target.value })}>
                <option value="" />
                {f.options.map((o) => <option key={o.value} value={o.value}>{label(o.label)}</option>)}
              </select>
            ) : (
              <input className="jw-input" type={f.type === "date" ? "date" : "text"} value={values[f.field_id]}
                data-testid={`worker-${f.field_id}`} onChange={(e) => setValues({ ...values, [f.field_id]: e.target.value })} />
            )}
          </label>
        ))}
        {missing > 0 && <p className="rounded-xl bg-rv px-3 py-2 text-sm text-rv-ink" role="status">{t(lang, "workerMissing", { n: missing })}</p>}
        {changedRememberable && (
          <label className="flex min-h-11 items-center gap-3 text-sm">
            <input type="checkbox" className="h-5 w-5 accent-primary" checked={remember} data-testid="worker-remember"
              onChange={(e) => setRemember(e.target.checked)} />
            {t(lang, "workerRemember")}
          </label>
        )}
        </div>
        <div className="shrink-0 border-t-[1.5px] border-line px-6 py-4">
          <button type="submit" className="jw-btn jw-primary min-h-12 w-full" data-testid="worker-continue">{t(lang, "workerContinue")}</button>
        </div>
      </form>
    </Panel>
  );
}
