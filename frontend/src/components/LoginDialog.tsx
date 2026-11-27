import { useState } from "react";
import { api, auth, type User } from "../lib/api";
import { t, type Lang } from "../lib/i18n";
import { Panel } from "./Panel";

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
    <Panel label={t(lang, "login")} onClose={onClose} width="max-w-[400px]">
      <form className="flex flex-col gap-3 overflow-y-auto p-6" onSubmit={(e) => { e.preventDefault(); void login(username, password); }}>
        <h2 className="jw-serif text-2xl font-medium">{t(lang, "login")}</h2>
        <p className="text-sm text-muted">{t(lang, "loginNeeded")}</p>
        <input className="jw-input" data-autofocus placeholder={t(lang, "username")} aria-label={t(lang, "username")} value={username} onChange={(e) => setU(e.target.value)} autoComplete="username" />
        <input className="jw-input" placeholder={t(lang, "password")} aria-label={t(lang, "password")} type="password" value={password} onChange={(e) => setP(e.target.value)} autoComplete="current-password" />
        {error && <p className="rounded-xl bg-bad px-3 py-2 text-sm text-bad-ink" role="alert">{error}</p>}
        <button className="jw-btn jw-primary min-h-12 w-full">{t(lang, "login")}</button>
        <div className="grid grid-cols-2 gap-2">
          <button type="button" onClick={() => login("asha", "asha123")} className="jw-btn jw-outline px-2 text-sm">{t(lang, "demoAsha")}</button>
          <button type="button" onClick={() => login("supervisor", "super123")} className="jw-btn jw-outline px-2 text-sm">{t(lang, "demoSupervisor")}</button>
        </div>
        <p className="text-xs text-muted">{t(lang, "demoUsers")}</p>
        <button type="button" onClick={onClose} className="jw-btn min-h-11 text-sm text-ink underline underline-offset-4">{t(lang, "close")}</button>
      </form>
    </Panel>
  );
}
