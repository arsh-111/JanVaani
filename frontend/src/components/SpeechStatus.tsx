import { useEffect, useState } from "react";
import { api } from "../lib/api";
import { t, type Key, type Lang } from "../lib/i18n";

interface Svc { state: string; since: string | null }

const TONE: Record<string, string> = {
  ok: "bg-ok text-ok-ink", out_of_credits: "bg-bad text-bad-ink", key_rejected: "bg-bad text-bad-ink",
  unavailable: "bg-rv text-rv-ink", not_used_yet: "bg-line text-ink", not_configured: "bg-line text-ink",
};

/** Supervisor only: is speech recognition / the spoken voice working? Shows e.g. "Out of credits" as soon as an
 *  interview runs into it, instead of only in the server log. Refreshes every minute. */
export function SpeechStatus({ lang }: { lang: Lang }) {
  const [st, setSt] = useState<Record<string, Svc> | null>(null);
  useEffect(() => {
    const load = () => void api<Record<string, Svc>>("/api/status/speech").then(setSt).catch(() => setSt(null));
    load();
    const id = setInterval(load, 60000);
    return () => clearInterval(id);
  }, []);
  if (!st) return null;
  return (
    <div className="jw-card p-5" data-testid="speech-status">
      <h3 className="jw-serif mb-2 text-lg font-medium">{t(lang, "speechService")}</h3>
      <ul className="flex flex-col gap-2">
        {(["stt", "tts"] as const).filter((k) => st[k]).map((k) => (
          <li key={k} className="flex flex-wrap items-center justify-between gap-2 text-sm">
            <span>{t(lang, k === "stt" ? "svcStt" : "svcTts")}</span>
            <span className={`jw-tag ${TONE[st[k].state] ?? "bg-line text-ink"}`} data-testid={`svc-${k}`}>
              {t(lang, `svc_${st[k].state}` as Key)}
              {st[k].since && st[k].state !== "ok" ? ` · ${new Date(st[k].since!).toLocaleString()}` : ""}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}
