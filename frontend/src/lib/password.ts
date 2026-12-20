// Password rules shown live as a checklist. The server applies the same rules (accounts.password_problems) and
// has the final say; this only gives the ASHA feedback while she types.
import { ApiError } from "./api";
import { t, type Key, type Lang } from "./i18n";

const COMMON = new Set(["password", "password1", "password123", "passw0rd", "12345678", "123456789", "1234567890",
  "qwerty123", "qwertyuiop", "11111111", "00000000", "abc12345", "abcd1234", "iloveyou", "welcome1", "welcome123",
  "admin123", "india123", "india@123", "asha1234", "asha@123", "JanVaani1", "sunita123", "letmein1", "pass1234",
  "pass@123", "test1234", "changeme1"]);

export interface PasswordCheck { len: boolean; letter: boolean; digit: boolean; common: boolean; personal: boolean; match: boolean }

// Drops trailing !@#$. characters; a loop instead of /[!@#$.]+$/ avoids quadratic regex backtracking.
function stripTrailingSymbols(s: string): string {
  let end = s.length;
  while (end > 0 && "!@#$.".includes(s[end - 1])) end--;
  return s.slice(0, end);
}

export function checkPassword(pw: string, confirm: string, loginId = "", email = ""): PasswordCheck {
  const low = pw.toLowerCase();
  const local = email.trim().toLowerCase().split("@")[0];
  return {
    len: pw.length >= 8 && pw.length <= 128,
    letter: /[A-Za-z]/.test(pw),
    digit: /\d/.test(pw),
    common: pw.length > 0 && !COMMON.has(low) && !COMMON.has(stripTrailingSymbols(low)) && !/^(.)\1{7,}$/.test(pw),
    personal: pw.length > 0 && !(loginId && low.includes(loginId.toLowerCase())) && !(local.length >= 4 && low.includes(local)),
    match: pw.length > 0 && pw === confirm,
  };
}

export const passwordOk = (c: PasswordCheck) => Object.values(c).every(Boolean);

/** Server error -> sentence in the screen language (codes from the backend's AccountError). */
export function authError(lang: Lang, e: unknown): string {
  if (e instanceof ApiError) {
    const d = e.detail;
    if (d && typeof d === "object" && typeof d.code === "string") {
      const key = `err_${d.code}` as Key;
      const text = t(lang, key, Object.fromEntries(Object.entries(d).filter(([, v]) => typeof v !== "object")) as Record<string, string>);
      if (text !== key) return text;
    }
    if (e.status === 401) return t(lang, "errWrongLogin");
  }
  return (e as Error)?.message ?? String(e);
}
