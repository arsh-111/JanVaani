import { progressText, type Progress } from "../lib/sessionMachine";
import { t, type Lang } from "../lib/i18n";

export function ProgressBar({ progress, lang }: { progress: Progress; lang: Lang }) {
  const pct = Math.max(0, Math.min(100, progress.percent));
  return (
    <div className="w-full" aria-label="progress">
      <div className="flex items-center justify-between text-sm text-slate-700 mb-1">
        <span data-testid="progress-text">{progressText(progress, t(lang, "progress"))}</span>
        <span className="font-semibold tabular-nums" data-testid="progress-pct">{pct}%</span>
      </div>
      <div className="h-3 w-full rounded-full bg-slate-200 overflow-hidden" role="progressbar"
        aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}>
        <div className="h-full rounded-full bg-emerald-600 transition-all duration-500" style={{ width: `${pct}%` }} />
      </div>
    </div>
  );
}
