import { useEffect, useState } from "react";
import { api, ApiError } from "../lib/api";
import { t, type Lang } from "../lib/i18n";

type Texts = Partial<Record<Lang, string>>;
interface Code { system: string; code: string; display: string }
interface Mapping { role: string; section?: string; code?: Code; values?: Record<string, Code> }
interface Standards {
  health: boolean; fields: Record<string, Mapping>; roles: Record<string, string>; sections: Record<string, string>;
  questions: { id: string; label: Texts; type: string }[];
}
// FHIR canonical code-system identifiers (never fetched); they must stay http:// to match the standard and the server.
const SYSTEMS = [{ id: "http://loinc.org", label: "LOINC" }, { id: "http://snomed.info/sct", label: "SNOMED CT" }]; // NOSONAR typescript:S5332

/** Supervisor: what each answer of a draft form *is*, for exports (role; for observations a LOINC / SNOMED CT code).
 * The server checks codes (LOINC shape, SNOMED check digit); unsure questions stay unmapped and export with a local code.
 * shortcut: coded answer options (values) are only set by built-in mappings; add a per-option editor when a form needs it. */
export function StandardsMap({ base, lang }: { base: string; lang: Lang }) {
  const [std, setStd] = useState<Standards | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState<Mapping>({ role: "" });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { void api<Standards>(`${base}/standards`).then(setStd).catch((e) => setError(String(e.message))); }, [base]);

  const put = async (body: { health?: boolean; fields?: Record<string, Mapping | null> }) => {
    setBusy(true); setError(null);
    try { setStd(await api<Standards>(`${base}/standards`, { method: "PUT", json: body })); setEditing(null); }
    catch (e) { setError(e instanceof ApiError ? e.message : String(e)); } finally { setBusy(false); }
  };
  const edit = (id: string) => { setEditing(id); setDraft(std?.fields[id] ?? { role: "" }); };
  const saveRow = (id: string) => {
    const m: Mapping = { role: draft.role || "none" }; // "none" also hides a built-in mapping
    if (draft.role === "observation") {
      m.section = draft.section;
      if (draft.code?.code) m.code = draft.code;
      if (draft.values) m.values = draft.values;
    }
    void put({ fields: { [id]: m } });
  };
  if (!std) return error ? <p role="alert" className="mt-3 rounded-xl bg-bad px-3 py-2 text-sm text-bad-ink">{error}</p> : <p className="mt-3 text-muted">…</p>;
  const code = draft.code ?? { system: SYSTEMS[0].id, code: "", display: "" };
  const input = "jw-input mt-1 min-h-11 text-sm";
  return (
    <div className="mt-3" data-testid="standards-map">
      <p className="text-sm text-muted">{t(lang, "standardsHelp")}</p>
      <label className="mt-2 flex min-h-11 items-center gap-2 text-sm">
        <input type="checkbox" className="h-5 w-5 accent-primary" checked={std.health} disabled={busy} data-testid="health-form"
          onChange={(e) => void put({ health: e.target.checked })} />
        {t(lang, "healthForm")}
      </label>
      {error && <p role="alert" className="mt-2 rounded-xl bg-bad px-3 py-2 text-sm text-bad-ink">{error}</p>}
      <ol className="mt-2 divide-y divide-line rounded-xl border-[1.5px] border-line">
        {std.questions.map((q) => {
          const m = std.fields[q.id];
          return (
            <li key={q.id} className="p-3 text-sm" data-testid="map-row">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div className="min-w-0">
                  <div className="font-medium">{q.label[lang] ?? q.label.en}</div>
                  <div className="text-xs text-muted" data-testid="map-summary">
                    {m ? std.roles[m.role] ?? m.role : t(lang, "mapNone")}
                    {m?.section && ` · ${std.sections[m.section]}`}{m?.code && ` · ${m.code.code} ${m.code.display}`}
                  </div>
                </div>
                {editing !== q.id && <button type="button" className="jw-btn jw-ghost min-h-11 px-3 text-sm" onClick={() => edit(q.id)} data-testid="map-edit">{t(lang, "mapEdit")}</button>}
              </div>
              {editing === q.id && (
                <div className="mt-2 grid gap-2 rounded-xl bg-bg p-3 sm:grid-cols-2">
                  <label className="text-xs font-semibold sm:col-span-2">{t(lang, "mapRole")}
                    <select className={input} value={draft.role} onChange={(e) => setDraft({ ...draft, role: e.target.value })} data-testid="map-role">
                      <option value="">{t(lang, "mapNone")}</option>
                      {Object.entries(std.roles).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                    </select>
                  </label>
                  {draft.role === "observation" && (
                    <>
                      <label className="text-xs font-semibold">{t(lang, "mapSection")}
                        <select className={input} value={draft.section ?? ""} onChange={(e) => setDraft({ ...draft, section: e.target.value })} data-testid="map-section">
                          <option value="" disabled>—</option>
                          {Object.entries(std.sections).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                        </select>
                      </label>
                      <label className="text-xs font-semibold">{t(lang, "mapSystem")}
                        <select className={input} value={code.system} onChange={(e) => setDraft({ ...draft, code: { ...code, system: e.target.value } })}>
                          {SYSTEMS.map((s) => <option key={s.id} value={s.id}>{s.label}</option>)}
                        </select>
                      </label>
                      <label className="text-xs font-semibold">{t(lang, "mapCode")}
                        <input className={input} value={code.code} inputMode="numeric" data-testid="map-code"
                          onChange={(e) => setDraft({ ...draft, code: { ...code, code: e.target.value.trim() } })} />
                      </label>
                      <label className="text-xs font-semibold">{t(lang, "mapDisplay")}
                        <input className={input} value={code.display} data-testid="map-display"
                          onChange={(e) => setDraft({ ...draft, code: { ...code, display: e.target.value } })} />
                      </label>
                    </>
                  )}
                  <div className="flex gap-2 sm:col-span-2">
                    <button type="button" disabled={busy} className="jw-btn jw-primary min-h-11 text-sm" onClick={() => saveRow(q.id)} data-testid="map-save">{t(lang, "mapSave")}</button>
                    {m && <button type="button" disabled={busy} className="jw-btn jw-ghost min-h-11 text-sm" onClick={() => void put({ fields: { [q.id]: null } })}>{t(lang, "mapClear")}</button>}
                    <button type="button" className="jw-btn jw-ghost min-h-11 text-sm" onClick={() => setEditing(null)}>{t(lang, "close")}</button>
                  </div>
                </div>
              )}
            </li>
          );
        })}
      </ol>
    </div>
  );
}
