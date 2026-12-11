import { useEffect, useState } from "react";
import { api, type User } from "../lib/api";
import { t, type Lang } from "../lib/i18n";
import { PROFILE_KEYS } from "./FormDraft";

/** Badge number and district are set by a supervisor (the server refuses them from the interviewer). */
export const SUPERVISOR_KEYS: readonly string[] = ["badge_no", "district"];

/** Settings > My details: the interviewer's own details that forms fill in for them. */
export function MyDetails({ lang }: { lang: Lang }) {
  const [profile, setProfile] = useState<Record<string, string> | null>(null);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [state, setState] = useState<"idle" | "saving" | "saved" | "error">("idle");

  useEffect(() => {
    api<User>("/api/auth/me").then((u) => { setProfile(u.profile ?? {}); setDraft(u.profile ?? {}); }).catch(() => setProfile({}));
  }, []);
  if (!profile) return null;

  const save = async () => {
    const changes = Object.fromEntries(PROFILE_KEYS.filter((k) => !SUPERVISOR_KEYS.includes(k) && (draft[k] ?? "") !== (profile[k] ?? ""))
      .map((k) => [k, draft[k] ?? ""]));
    setState("saving");
    try {
      const u = await api<User>("/api/auth/me/profile", { method: "PATCH", json: changes });
      setProfile(u.profile ?? {});
      setState("saved");
    } catch {
      setState("error");
    }
  };
  return (
    <form className="grid gap-3" data-testid="my-details" onSubmit={(e) => { e.preventDefault(); void save(); }}>
      {PROFILE_KEYS.map((k) => SUPERVISOR_KEYS.includes(k) ? (
        <div key={k} className="flex flex-col gap-1">
          <span className="jw-label">{t(lang, `prof_${k}`)}</span>
          <span className="text-sm" data-testid={`my-${k}`}>{profile[k] || "—"} <span className="text-xs text-muted">· {t(lang, "setBySupervisor")}</span></span>
        </div>
      ) : (
        <label key={k} className="flex flex-col gap-1">
          <span className="jw-label">{t(lang, `prof_${k}`)}</span>
          <input className="jw-input" value={draft[k] ?? ""} maxLength={120} data-testid={`my-${k}`}
            onChange={(e) => { setDraft({ ...draft, [k]: e.target.value }); setState("idle"); }} />
        </label>
      ))}
      <button type="submit" disabled={state === "saving"} className="jw-btn jw-outline min-h-12" data-testid="my-details-save">
        {state === "saved" ? t(lang, "detailsSaved") : t(lang, "saveQuestion")}
      </button>
      {state === "error" && <p className="text-sm text-bad-ink" role="alert">{t(lang, "detailsError")}</p>}
    </form>
  );
}
