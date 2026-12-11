import { useEffect, useState } from "react";
import { api, auth, type User } from "../lib/api";
import { t, type Lang } from "../lib/i18n";
import { authError } from "../lib/password";
import { AuthFlow } from "./AuthFlow";
import { Panel } from "./Panel";

export type LoginMode = "login" | "signup" | "reset";

/** Log in with login ID + password; or create an account / reset a password with a mobile OTP. */
export function LoginDialog({ lang, onDone, onClose, initialMode = "login", initialError = null }: {
  lang: Lang; onDone: (u: User) => void; onClose: () => void; initialMode?: LoginMode; initialError?: string | null;
}) {
  const [mode, setMode] = useState<LoginMode>(initialMode);
  const [username, setU] = useState("");
  const [password, setP] = useState("");
  const [error, setError] = useState<string | null>(initialError);
  const [google, setGoogle] = useState(false); // shown only when the server has Google sign-in set up
  useEffect(() => {
    api<{ google: boolean }>("/api/auth/providers").then((r) => setGoogle(!!r.google), () => setGoogle(false));
  }, []);
  const [notice, setNotice] = useState<string | null>(null);
  const login = async (u: string, p: string) => {
    setError(null);
    try {
      const r = await api<{ token: string; user: User }>("/api/auth/login", { method: "POST", json: { username: u, password: p } });
      auth.save(r.token, r.user);
      onDone(r.user);
    } catch (e) { setError(authError(lang, e)); }
  };
  const back = (msg?: string, loginId?: string) => {
    setMode("login"); setError(null); setNotice(msg ?? null);
    if (loginId) setU(loginId);
    setP("");
  };
  const label = mode === "login" ? t(lang, "login") : t(lang, mode === "signup" ? "signupTitle" : "resetTitle");
  return (
    <Panel label={label} onClose={onClose} width="max-w-[420px]" testId="login-dialog">
      {mode !== "login" ? (
        <AuthFlow key={mode} purpose={mode} lang={lang} onBack={() => back()}
          onDone={(loginId) => back(t(lang, mode === "signup" ? "signupDone" : "resetDone"), loginId)} />
      ) : (
        <form className="flex flex-col gap-3 overflow-y-auto p-6" onSubmit={(e) => { e.preventDefault(); void login(username, password); }}>
          <h2 className="jw-serif text-2xl font-medium">{t(lang, "login")}</h2>
          {notice ? <p className="rounded-xl bg-ok px-3 py-2 text-sm text-ok-ink" role="status" data-testid="auth-notice">✓ {notice}</p>
            : <p className="text-sm text-muted">{t(lang, "loginNeeded")}</p>}
          <input className="jw-input" data-autofocus placeholder={t(lang, "loginId")} aria-label={t(lang, "loginId")} value={username}
            onChange={(e) => setU(e.target.value)} autoComplete="username" autoCapitalize="none" data-testid="login-id" />
          <input className="jw-input" placeholder={t(lang, "password")} aria-label={t(lang, "password")} type="password" value={password}
            onChange={(e) => setP(e.target.value)} autoComplete="current-password" data-testid="login-password" />
          {error && <p className="rounded-xl bg-bad px-3 py-2 text-sm text-bad-ink" role="alert">{error}</p>}
          <button className="jw-btn jw-primary min-h-12 w-full" data-testid="login-submit">{t(lang, "login")}</button>
          {google && (
            <div className="flex flex-col gap-3" data-testid="google-signin">
              <div className="flex items-center gap-3 text-sm text-muted" aria-hidden="true">
                <span className="h-[1.5px] flex-1 bg-line" />{t(lang, "orDivider")}<span className="h-[1.5px] flex-1 bg-line" />
              </div>
              {/* a plain link: the server runs the whole Google flow, so no Google script ever loads in this page */}
              <a href="/api/auth/google/start" className="jw-btn jw-outline min-h-12 w-full gap-3 bg-surface" data-testid="google-button">
                <GoogleLogo />{t(lang, "googleSignIn")}
              </a>
            </div>
          )}
          <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
            <button type="button" onClick={() => { setMode("reset"); setNotice(null); }} data-testid="forgot-password"
              className="min-h-11 font-semibold text-primary-dark">{t(lang, "forgotPassword")}</button>
            <button type="button" onClick={() => { setMode("signup"); setNotice(null); }} data-testid="go-signup"
              className="min-h-11 font-semibold text-primary-dark">{t(lang, "newAccount")}</button>
          </div>
          <button type="button" onClick={onClose} className="jw-btn min-h-11 text-sm text-ink underline underline-offset-4">{t(lang, "close")}</button>
        </form>
      )}
    </Panel>
  );
}

/** Google's standard four-colour "G" (inline: nothing is fetched from Google). */
function GoogleLogo() {
  return (
    <svg viewBox="0 0 48 48" width="20" height="20" aria-hidden="true" focusable="false">
      <path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z" />
      <path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z" />
      <path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z" />
      <path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z" />
    </svg>
  );
}
