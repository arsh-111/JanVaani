import { t, type Lang } from "../lib/i18n";
import { Panel } from "./Panel";

/** Stop: one decision instead of re-asking every missing answer. Counts come from the backend's progress. */
export function StopDialog({ lang, remaining, onReviewNow, onContinue }: {
  lang: Lang; remaining: number; onReviewNow: () => void; onContinue: () => void;
}) {
  return (
    <Panel label={t(lang, "stopTitle")} onClose={onContinue} width="max-w-md" testId="stop-dialog">
      <div className="flex flex-col gap-4 p-6">
        <h2 className="jw-serif text-2xl font-medium">{t(lang, "stopTitle")}</h2>
        <p className="text-ink" data-testid="stop-summary">
          {remaining > 0 ? t(lang, "stopUnanswered", { n: remaining }) : t(lang, "stopAllAnswered")}
        </p>
        <div className="grid gap-2 sm:grid-cols-2">
          <button type="button" onClick={onReviewNow} data-testid="review-now" className="jw-btn jw-primary min-h-12">{t(lang, "reviewNow")}</button>
          <button type="button" onClick={onContinue} data-testid="continue-interview" data-autofocus className="jw-btn jw-ghost min-h-12">{t(lang, "continueInterview")}</button>
        </div>
      </div>
    </Panel>
  );
}
