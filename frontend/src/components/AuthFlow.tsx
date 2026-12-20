import { useEffect, useState } from "react";
import { Icon } from "./icons";
import { api } from "../lib/api";
import { t, type Lang } from "../lib/i18n";
import { authError, checkPassword, passwordOk } from "../lib/password";

type Purpose = "signup" | "reset";
type Step = "email" | "otp" | "password";

/** Same as /^[^\s@]+@[^\s@]+\.[^\s@]+$/ without regex backtracking: one "@", no whitespace,
 *  a non-empty local part, and a "." in the domain with at least one character on each side. */
function looksLikeEmail(value: string): boolean {
  const at = value.indexOf("@");
  if (at < 1 || at !== value.lastIndexOf("@") || /\s/.test(value)) return false;
  return value.slice(at + 2, -1).includes(".");
}

/** Sign up (only email addresses a supervisor registered) or forgotten password, with ONE emailed code:
 *  email -> code -> (login ID +) new password + confirm -> back to log in. */
export function AuthFlow({ purpose, lang, onDone, onBack }: {
  purpose: Purpose; lang: Lang; onDone: (loginId?: string) => void; onBack: () => void;
}) {
  const [step, setStep] = useState<Step>("email");
  const [email, setEmail] = useState("");
  const [shownEmail, setShownEmail] = useState("");
  const [code, setCode] = useState("");
  const [ticket, setTicket] = useState("");
  const [loginId, setLoginId] = useState("");
  const [pw, setPw] = useState("");
  const [confirm, setConfirm] = useState("");
  const [show, setShow] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [wait, setWait] = useState(0);
  const [devCode, setDevCode] = useState<string | null>(null);

  useEffect(() => {
    if (wait <= 0) return;
    const id = setTimeout(() => setWait(wait - 1), 1000);
    return () => clearTimeout(id);
  }, [wait]);

  const run = async (fn: () => Promise<void>) => {
    setBusy(true); setError(null);
    try { await fn(); } catch (e) { setError(authError(lang, e)); } finally { setBusy(false); }
  };
  const sendOtp = () => run(async () => {
    const r = await api<{ resend_after: number; email: string; dev_code?: string }>("/api/auth/otp", { method: "POST", json: { email, purpose } });
    setShownEmail(r.email); setWait(r.resend_after); setCode(""); setDevCode(r.dev_code ?? null); setStep("otp");
  });
  const verify = () => run(async () => {
    const r = await api<{ ticket: string }>("/api/auth/otp/verify", { method: "POST", json: { email, purpose, code } });
    setTicket(r.ticket); setStep("password");
  });
  const finish = () => run(async () => {
    if (purpose === "signup") {
      const r = await api<{ login_id: string }>("/api/auth/signup", { method: "POST", json: { ticket, login_id: loginId, password: pw, confirm } });
      onDone(r.login_id);
    } else {
      await api("/api/auth/password-reset", { method: "POST", json: { ticket, password: pw, confirm } });
      onDone();
    }
  });

  const rules = checkPassword(pw, confirm, purpose === "signup" ? loginId : "", email);
  const canSave = passwordOk(rules) && (purpose === "reset" || /^[a-z][a-z0-9._-]{2,31}$/.test(loginId.trim().toLowerCase()));
  return (
    <div className="flex flex-col gap-3 overflow-y-auto p-6" data-testid={`auth-${purpose}`}>
      <h2 className="jw-serif text-2xl font-medium">{t(lang, purpose === "signup" ? "signupTitle" : "resetTitle")}</h2>
      {step === "email" && (
        <form className="flex flex-col gap-3" onSubmit={(e) => { e.preventDefault(); void sendOtp(); }}>
          <label className="flex flex-col gap-1">
            <span className="jw-label">{t(lang, "emailLabel")}</span>
            <input className="jw-input" data-autofocus type="email" inputMode="email" autoComplete="email" autoCapitalize="none"
              spellCheck={false} value={email} onChange={(e) => setEmail(e.target.value)} placeholder="name@gmail.com"
              data-testid="auth-email" aria-describedby="email-help" />
          </label>
          <p id="email-help" className="-mt-1 text-xs text-muted">{t(lang, purpose === "signup" ? "emailHelpSignup" : "emailHelpReset")}</p>
          <button type="submit" disabled={busy || !looksLikeEmail(email.trim())} className="jw-btn jw-primary min-h-12" data-testid="send-otp">{t(lang, "sendOtp")}</button>
        </form>
      )}
      {step === "otp" && (
        <form className="flex flex-col gap-3" onSubmit={(e) => { e.preventDefault(); void verify(); }}>
          <p className="text-sm text-ink" data-testid="otp-sent">{t(lang, "otpSentTo", { email: shownEmail })}</p>
          {devCode && <p className="rounded-xl bg-line px-3 py-2 text-xs text-muted" data-testid="dev-code">DEV · OTP {devCode}</p>}
          <label className="flex flex-col gap-1">
            <span className="jw-label">{t(lang, "otpLabel")}</span>
            <input className="jw-input text-center text-2xl tracking-[0.5em]" data-autofocus inputMode="numeric" autoComplete="one-time-code"
              maxLength={6} value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, "").slice(0, 6))} data-testid="auth-otp" />
          </label>
          <button type="submit" disabled={busy || code.length !== 6} className="jw-btn jw-primary min-h-12" data-testid="verify-otp">{t(lang, "verifyOtp")}</button>
          <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
            <button type="button" disabled={busy || wait > 0} onClick={() => void sendOtp()} data-testid="resend-otp"
              className="min-h-11 font-semibold text-primary-dark disabled:text-muted">
              {wait > 0 ? t(lang, "resendIn", { s: wait }) : t(lang, "resendOtp")}
            </button>
            <button type="button" onClick={() => { setStep("email"); setError(null); }} className="min-h-11 text-muted underline underline-offset-4">{t(lang, "changeEmail")}</button>
          </div>
        </form>
      )}
      {step === "password" && (
        <form className="flex flex-col gap-3" onSubmit={(e) => { e.preventDefault(); if (canSave) void finish(); }}>
          {purpose === "signup" && (
            <label className="flex flex-col gap-1">
              <span className="jw-label">{t(lang, "chooseLoginId")}</span>
              <input className="jw-input" data-autofocus autoComplete="username" autoCapitalize="none" value={loginId}
                onChange={(e) => setLoginId(e.target.value.toLowerCase())} data-testid="auth-login-id" />
              <span className="text-xs text-muted">{t(lang, "loginIdHelp")}</span>
            </label>
          )}
          <label className="flex flex-col gap-1">
            <span className="jw-label">{t(lang, "newPassword")}</span>
            <input className="jw-input" type={show ? "text" : "password"} autoComplete="new-password" value={pw} onChange={(e) => setPw(e.target.value)} data-testid="auth-password" />
          </label>
          <label className="flex flex-col gap-1">
            <span className="jw-label">{t(lang, "confirmPassword")}</span>
            <input className="jw-input" type={show ? "text" : "password"} autoComplete="new-password" value={confirm} onChange={(e) => setConfirm(e.target.value)} data-testid="auth-confirm" />
          </label>
          <label className="flex min-h-11 items-center gap-2 text-sm">
            <input type="checkbox" className="h-5 w-5 accent-primary" checked={show} onChange={(e) => setShow(e.target.checked)} /> {t(lang, "showPassword")}
          </label>
          <ul className="grid gap-1 text-sm" data-testid="password-rules" aria-live="polite">
            {([["len", "rule_len"], ["letter", "rule_letter"], ["digit", "rule_digit"], ["common", "rule_common"], ["personal", "rule_personal"], ["match", "rule_match"]] as const).map(([k, label]) => (
              <li key={k} className={rules[k] ? "text-ok-ink" : "text-muted"} data-ok={rules[k]}><Icon name={rules[k] ? "check" : "circle"} className="mr-1 inline h-4 w-4 align-[-3px]" />{t(lang, label)}</li>
            ))}
          </ul>
          <button type="submit" disabled={busy || !canSave} className="jw-btn jw-primary min-h-12" data-testid="auth-save">
            {t(lang, purpose === "signup" ? "createAccount" : "savePassword")}
          </button>
        </form>
      )}
      {error && <p className="rounded-xl bg-bad px-3 py-2 text-sm text-bad-ink" role="alert" data-testid="auth-error">{error}</p>}
      <button type="button" onClick={onBack} className="jw-btn min-h-11 text-sm text-ink underline underline-offset-4" data-testid="back-to-login">{t(lang, "backToLogin")}</button>
    </div>
  );
}
