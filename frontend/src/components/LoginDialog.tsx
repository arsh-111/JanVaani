import { useState } from "react";
import { api, auth, type User } from "../lib/api";
import { t, type Lang } from "../lib/i18n";

export function LoginDialog({ lang, onDone, onClose }: { lang: Lang; onDone: (u: User) => void; onClose: () => void }) {
  const [username, setU] = useState("");
  const [password, setP] = useState("");
  const [error, setError] = useState<string | null>(null);
  const login = async (u: string, p: string) => {
    setError(null);
    try {
      const r = await api<{ token: string; user: User }>("/api/auth/login", { method: "POST", json: { username: u, password: p } });
      auth.save(r.token, r.user);
      onDone(r.user);
    } catch (e) { setError((e as Error).message); }
  };
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-3" role="dialog" aria-modal="true" aria-label={t(lang, "login")}>
      <form className="w-full max-w-sm rounded-2xl bg-white p-5 shadow-2xl" onSubmit={(e) => { e.preventDefault(); void login(username, password); }}>
        <h2 className="mb-1 text-lg font-bold">{t(lang, "login")}</h2>
        <p className="mb-3 text-sm text-slate-500">{t(lang, "loginNeeded")}</p>
        <input className="mb-2 min-h-12 w-full rounded-xl border px-3" placeholder={t(lang, "username")} value={username} onChange={(e) => setU(e.target.value)} autoComplete="username" />
        <input className="mb-2 min-h-12 w-full rounded-xl border px-3" placeholder={t(lang, "password")} type="password" value={password} onChange={(e) => setP(e.target.value)} autoComplete="current-password" />
        {error && <p className="mb-2 text-sm text-rose-700" role="alert">{error}</p>}
        <button className="min-h-12 w-full rounded-xl bg-sky-700 font-semibold text-white">{t(lang, "login")}</button>
        <div className="mt-3 grid grid-cols-2 gap-2">
          <button type="button" onClick={() => login("asha", "asha123")} className="min-h-12 rounded-xl border-2 border-sky-700 text-sm font-semibold text-sky-800">{t(lang, "demoAsha")}</button>
          <button type="button" onClick={() => login("supervisor", "super123")} className="min-h-12 rounded-xl border border-slate-300 text-sm font-semibold">{t(lang, "demoSupervisor")}</button>
        </div>
        <p className="mt-2 text-xs text-slate-400">Synthetic demo users: asha / asha123, supervisor / super123</p>
        <button type="button" onClick={onClose} className="mt-2 min-h-12 w-full text-sm text-slate-500">{t(lang, "close")}</button>
      </form>
    </div>
  );
}
