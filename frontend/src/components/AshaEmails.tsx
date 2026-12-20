import { useEffect, useState } from "react";
import { api } from "../lib/api";
import { t, type Lang } from "../lib/i18n";
import { authError } from "../lib/password";
import { PROFILE_KEYS } from "./FormDraft";

const TEAM_KEYS = PROFILE_KEYS.filter((k) => k !== "name"); // the name is the entry's own

interface Entry { id: number; email: string; full_name: string; profile: Record<string, string>; login_id: string | null; registered: boolean; google?: boolean }

/** Supervisor: the ASHA email addresses allowed to sign up. Only these addresses can create an account; the
 *  one-time code is emailed to them. */
export function AshaEmails({ lang }: { lang: Lang }) {
  const [rows, setRows] = useState<Entry[]>([]);
  const [email, setEmail] = useState("");
  const [name, setName] = useState("");
  const [village, setVillage] = useState("");
  const [district, setDistrict] = useState("");
  const [badge, setBadge] = useState("");
  const [editing, setEditing] = useState<number | null>(null);
  const [details, setDetails] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const load = () => void api<Entry[]>("/api/asha-emails").then(setRows).catch(() => setRows([]));
  useEffect(load, []);

  const add = async () => {
    setBusy(true); setError(null);
    try {
      await api("/api/asha-emails", { method: "POST", json: { email, full_name: name, village: village || null, district: district || null, badge_no: badge || null } });
      setEmail(""); setName(""); setVillage(""); setDistrict(""); setBadge("");
      load();
    } catch (e) { setError(authError(lang, e)); } finally { setBusy(false); }
  };
  const saveDetails = async (r: Entry) => {
    setError(null);
    const changes = Object.fromEntries(TEAM_KEYS.filter((k) => (details[k] ?? "") !== (r.profile?.[k] ?? "")).map((k) => [k, details[k] ?? ""]));
    try {
      await api(`/api/asha-emails/${r.id}/profile`, { method: "PATCH", json: changes });
      setEditing(null);
      load();
    } catch (e) { setError(authError(lang, e)); }
  };
  const remove = async (id: number) => {
    setError(null);
    try { await api(`/api/asha-emails/${id}`, { method: "DELETE" }); load(); } catch (e) { setError(authError(lang, e)); }
  };

  return (
    <div className="jw-card p-5" data-testid="asha-emails">
      <h3 className="jw-serif text-lg font-medium">{t(lang, "ashaEmails")}</h3>
      <p className="mb-3 text-xs text-muted">{t(lang, "ashaEmailsHelp")}</p>
      <form className="grid gap-2 sm:grid-cols-2" onSubmit={(e) => { e.preventDefault(); void add(); }}>
        <input className="jw-input min-h-11" placeholder={t(lang, "emailLabel")} aria-label={t(lang, "emailLabel")} type="email"
          inputMode="email" autoComplete="off" autoCapitalize="none" value={email} onChange={(e) => setEmail(e.target.value)} data-testid="new-email" />
        <input className="jw-input min-h-11" placeholder={t(lang, "ashaName")} aria-label={t(lang, "ashaName")}
          value={name} onChange={(e) => setName(e.target.value)} data-testid="new-name" />
        <input className="jw-input min-h-11" placeholder={t(lang, "village")} aria-label={t(lang, "village")}
          value={village} onChange={(e) => setVillage(e.target.value)} />
        <input className="jw-input min-h-11" placeholder={t(lang, "prof_district")} aria-label={t(lang, "prof_district")}
          value={district} onChange={(e) => setDistrict(e.target.value)} data-testid="new-district" />
        <input className="jw-input min-h-11" placeholder={t(lang, "prof_badge_no")} aria-label={t(lang, "prof_badge_no")}
          value={badge} onChange={(e) => setBadge(e.target.value)} data-testid="new-badge" />
        <button type="submit" disabled={busy || !email.trim() || !name.trim()} className="jw-btn jw-primary min-h-11 text-sm" data-testid="add-email">+ {t(lang, "addEmail")}</button>
      </form>
      {error && <p className="mt-2 rounded-xl bg-bad px-3 py-2 text-sm text-bad-ink" role="alert">{error}</p>}
      {rows.length > 0 && (
        <ul className="mt-3 flex flex-col gap-2">
          {rows.map((r) => (
            <li key={r.id} className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border-[1.5px] border-line px-3 py-2" data-testid="email-row">
              <div className="min-w-0">
                <div className="font-semibold">{r.full_name} <span className="break-all text-xs font-normal text-muted">{r.email}</span></div>
                {(r.profile?.badge_no || r.profile?.district || r.profile?.village) && (
                  <div className="text-xs text-muted" data-testid="email-details">
                    {[r.profile.badge_no, r.profile.district, r.profile.village].filter(Boolean).join(" · ")}
                  </div>
                )}
              </div>
              <div className="flex items-center gap-2">
                <span className={`jw-tag ${r.registered ? "bg-ok text-ok-ink" : "bg-rv text-rv-ink"}`} data-testid="email-status">
                  {r.registered ? t(lang, "statusRegistered", { id: r.login_id ?? "" }) : t(lang, "statusWaiting")}
                </span>
                {r.google && <span className="jw-tag bg-surface text-muted" data-testid="email-google">{t(lang, "statusGoogle")}</span>}
                <button onClick={() => { setEditing(editing === r.id ? null : r.id); setDetails({ ...(r.profile ?? {}) }); }}
                  className="jw-btn jw-ghost min-h-10 px-3 text-xs" aria-expanded={editing === r.id} data-testid="edit-details">{t(lang, "editDetails")}</button>
                {!r.registered && (
                  <button onClick={() => void remove(r.id)} className="jw-btn jw-ghost min-h-10 px-3 text-xs" aria-label={`${t(lang, "remove")} ${r.full_name}`}>{t(lang, "remove")}</button>
                )}
              </div>
              {editing === r.id && (
                <form className="grid w-full gap-2 sm:grid-cols-2" data-testid="details-form"
                  onSubmit={(e) => { e.preventDefault(); void saveDetails(r); }}>
                  {TEAM_KEYS.map((k) => (
                    <label key={k} className="flex flex-col gap-1 text-xs font-semibold">{t(lang, `prof_${k}`)}
                      <input className="jw-input min-h-11" value={details[k] ?? ""} maxLength={120} data-testid={`detail-${k}`}
                        onChange={(e) => setDetails({ ...details, [k]: e.target.value })} />
                    </label>
                  ))}
                  <button type="submit" className="jw-btn jw-primary min-h-11 text-sm sm:col-span-2" data-testid="save-details">{t(lang, "saveQuestion")}</button>
                </form>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
