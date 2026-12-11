import { useEffect, useState } from "react";
import { t, type Lang } from "../lib/i18n";
import { Icon } from "./icons";
import { Panel } from "./Panel";

export interface Progress {
  name: string;
  step: "read" | "ai" | "done";
  ai: boolean; // form AI is on for this draft, so its step is shown
  found?: number;
  note?: string;
}

/** Supervisor: where a just-uploaded PDF is (read on the server, then tidied by AI). Each step is a real request,
 *  so a step only shows done when the server has finished it. */
export function UploadProgress({ lang, p, onClose }: { lang: Lang; p: Progress; onClose: () => void }) {
  const [secs, setSecs] = useState(0);
  useEffect(() => {
    setSecs(0);
    if (p.step === "done") return;
    const id = window.setInterval(() => setSecs((s) => s + 1), 1000);
    return () => window.clearInterval(id);
  }, [p.step]);

  const steps = [
    { key: "read", label: t(lang, "progRead") },
    ...(p.ai ? [{ key: "ai", label: t(lang, "progAi") }] : []),
  ];
  const at = p.step === "done" ? steps.length : steps.findIndex((s) => s.key === p.step);
  const done = p.step === "done";

  return (
    <Panel label={t(lang, "progTitle")} onClose={done ? onClose : undefined} testId="upload-progress">
      <div className="px-6 py-5">
        <h2 className="jw-serif text-[22px] font-medium leading-tight">{t(lang, "progTitle")}</h2>
        <p className="mt-1 truncate text-sm text-muted">{p.name}</p>
        <ol className="mt-4 space-y-3" aria-live="polite">
          {steps.map((s, i) => (
            <li key={s.key} className={`flex items-center gap-3 text-[15px] ${i > at ? "text-muted" : "text-ink"}`}
              data-testid={`prog-${s.key}`} data-state={i < at ? "done" : i === at ? "active" : "waiting"}>
              {i < at ? <Icon name="check" className="h-5 w-5 text-ok-ink" />
                : i === at ? <span className="h-5 w-5 rounded-full border-2 border-line border-t-primary motion-safe:animate-spin" aria-hidden="true" />
                  : <span className="h-5 w-5 rounded-full border-2 border-line" aria-hidden="true" />}
              <span className="flex-1">{s.label}</span>
              {i === at && <span className="text-sm tabular-nums text-muted">{t(lang, "progSecs", { n: secs })}</span>}
            </li>
          ))}
        </ol>
        {done && (
          <div className="mt-5">
            <p className="font-medium">{t(lang, "draftReady", { n: p.found ?? 0 })}</p>
            {p.note && <p className="mt-1 text-sm text-muted" data-testid="prog-note">{p.note}</p>}
            <button className="jw-btn jw-primary mt-4 min-h-12 w-full text-sm" onClick={onClose} data-autofocus data-testid="prog-review">
              {t(lang, "progReview")}
            </button>
          </div>
        )}
      </div>
    </Panel>
  );
}
