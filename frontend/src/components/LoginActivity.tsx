import { useEffect, useState } from "react";
import { api } from "../lib/api";
import { bcp47, t, type Lang } from "../lib/i18n";
import { GoogleLogo, Icon } from "./icons";

export interface Login { id: number; name: string; login_id: string; role: "asha" | "supervisor"; method: "google" | "password"; at: string }

/** Day heading for a sign-in: Today / Yesterday / "10 Dec 2026", in the screen language. */
function dayLabel(lang: Lang, d: Date, now = new Date()): string {
  const start = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const days = Math.round((start(now) - start(d)) / 86_400_000);
  if (days === 0) return t(lang, "today");
  if (days === 1) return t(lang, "yesterday");
  return d.toLocaleDateString(bcp47(lang), { day: "numeric", month: "short", year: "numeric" });
}

/** Supervisor's Activity: who signed in, how (Google or login ID + password) and when, grouped by day. */
export function LoginActivity({ lang }: { lang: Lang }) {
  const [rows, setRows] = useState<Login[] | null>(null);
  useEffect(() => { void api<Login[]>("/api/audit/logins").then(setRows).catch(() => setRows([])); }, []);
  if (rows === null) return null;
  if (!rows.length) return <p className="jw-card px-5 py-4 text-muted" data-testid="login-activity">{t(lang, "noLogins")}</p>;
  const groups: { day: string; items: Login[] }[] = [];
  for (const r of rows) {
    const day = dayLabel(lang, new Date(r.at));
    if (groups.at(-1)?.day !== day) groups.push({ day, items: [] });
    groups.at(-1)!.items.push(r);
  }
  return (
    <div className="flex flex-col gap-5" data-testid="login-activity">
      {groups.map((g) => (
        <section key={g.day} aria-label={g.day}>
          <h3 className="mb-2 px-1 text-xs font-semibold uppercase tracking-wide text-muted">{g.day}</h3>
          <ol className="jw-card p-0">
            {g.items.map((r) => {
              const via = t(lang, r.method === "google" ? "viaGoogle" : "viaPassword");
              return (
                <li key={r.id} className="flex items-center gap-4 border-b border-line px-5 py-3 last:border-0" data-testid="login-row">
                  <span className="grid h-10 w-10 shrink-0 place-items-center rounded-full border-[1.5px] border-line bg-surface text-muted"
                    title={via} data-testid={`login-via-${r.method}`}>
                    {r.method === "google" ? <GoogleLogo /> : <Icon name="key" />}
                    <span className="sr-only">{via}</span>
                  </span>
                  <div className="min-w-0 flex-1">
                    <div className="truncate font-semibold">{r.name}</div>
                    <div className="truncate text-sm text-muted">
                      {r.login_id} · {t(lang, r.role === "supervisor" ? "roleSupervisor" : "roleAsha")}
                    </div>
                  </div>
                  <time dateTime={r.at} className="shrink-0 text-sm tabular-nums text-muted">
                    {new Date(r.at).toLocaleTimeString(bcp47(lang), { hour: "numeric", minute: "2-digit" })}
                  </time>
                </li>
              );
            })}
          </ol>
        </section>
      ))}
    </div>
  );
}
