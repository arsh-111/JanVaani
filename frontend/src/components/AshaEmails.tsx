import { useEffect, useState } from "react";
import { api } from "../lib/api";
import { t, type Lang } from "../lib/i18n";
import { authError } from "../lib/password";

interface Entry { id: number; email: string; full_name: string; profile: Record<string, string>; login_id: string | null; registered: boolean; google?: boolean }

/** Supervisor: the ASHA email addresses allowed to sign up. Only these addresses can create an account; the
 *  one-time code is emailed to them. */
export function AshaEmails({ lang }: { lang: Lang }) {
  const [rows, setRows] = useState<Entry[]>([]);
  const [email, setEmail] = useState("");
  const [name, setName] = useState("");
  const [village, setVillage] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const load = () => void api<Entry[]>("/api/asha-emails").then(setRows).catch(() => setRows([]));
  useEffect(load, []);

  const add = async () => {
    setBusy(true); setError(null);
    try {
      await api("/api/asha-emails", { method: "POST", json: { email, full_name: name, village: village || null } });
      setEmail(""); setName(""); setVillage("");
      load();
    } catch (e) { setError(authError(lang, e)); } finally { setBusy(false); }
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
        <button disabled={busy || !email.trim() || !name.trim()} className="jw-btn jw-primary min-h-11 text-sm" data-testid="add-email">+ {t(lang, "addEmail")}</button>
      </form>
      {error && <p className="mt-2 rounded-xl bg-bad px-3 py-2 text-sm text-bad-ink" role="alert">{error}</p>}
      {rows.length > 0 && (
        <ul className="mt-3 flex flex-col gap-2">
          {rows.map((r) => (
            <li key={r.id} className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border-[1.5px] border-line px-3 py-2" data-testid="email-row">
              <div className="min-w-0">
                <div className="font-semibold">{r.full_name} <span className="break-all text-xs font-normal text-muted">{r.email}</span></div>
                {r.profile?.village && <div className="text-xs text-muted">{r.profile.village}</div>}
              </div>
              <div className="flex items-center gap-2">
                <span className={`jw-tag ${r.registered ? "bg-ok text-ok-ink" : "bg-rv text-rv-ink"}`} data-testid="email-status">
                  {r.registered ? t(lang, "statusRegistered", { id: r.login_id ?? "" }) : t(lang, "statusWaiting")}
                </span>
                {r.google && <span className="jw-tag bg-surface text-muted" data-testid="email-google">{t(lang, "statusGoogle")}</span>}
                {!r.registered && (
                  <button onClick={() => void remove(r.id)} className="jw-btn jw-ghost min-h-10 px-3 text-xs" aria-label={`${t(lang, "remove")} ${r.full_name}`}>{t(lang, "remove")}</button>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
