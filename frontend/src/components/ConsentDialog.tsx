import { useState } from "react";
import { t, type Lang } from "../lib/i18n";
import { Panel } from "./Panel";

/** Bump when the notice wording changes: each record keeps the version the family heard. */
export const NOTICE_VERSION = "2026-12-v1";
export interface Consent { screening: boolean; share: boolean; notice_version: string; language: Lang }

/** DPDP: the notice is read out and the family's choice recorded before any answer is taken. Declining starts nothing. */
export function ConsentDialog({ lang, onAgree, onCancel }: { lang: Lang; onAgree: (c: Consent) => void; onCancel: () => void }) {
  const [screening, setScreening] = useState(false);
  const [share, setShare] = useState(false);
  return (
    <Panel label={t(lang, "consentTitle")} onClose={onCancel} width="max-w-md" testId="consent-dialog">
      <div className="flex flex-col gap-4 p-6">
        <h2 className="jw-serif text-2xl font-medium">{t(lang, "consentTitle")}</h2>
        <p className="text-ink" lang={lang}>{t(lang, "consentNotice")}</p>
        <label className="flex min-h-11 items-start gap-3">
          <input type="checkbox" className="mt-0.5 h-5 w-5 shrink-0 accent-primary" checked={screening} data-testid="consent-screening"
            onChange={(e) => { setScreening(e.target.checked); if (!e.target.checked) setShare(false); }} />
          <span>{t(lang, "consentScreening")}</span>
        </label>
        <label className="flex min-h-11 items-start gap-3">
          <input type="checkbox" className="mt-0.5 h-5 w-5 shrink-0 accent-primary" checked={share} disabled={!screening} data-testid="consent-share"
            onChange={(e) => setShare(e.target.checked)} />
          <span className={screening ? "" : "text-muted"}>{t(lang, "consentShare")}</span>
        </label>
        <div className="grid gap-2 sm:grid-cols-2">
          <button type="button" disabled={!screening} data-testid="consent-agree" className="jw-btn jw-primary min-h-12"
            onClick={() => onAgree({ screening, share, notice_version: NOTICE_VERSION, language: lang })}>{t(lang, "consentAgree")}</button>
          <button type="button" onClick={onCancel} data-testid="consent-cancel" className="jw-btn jw-ghost min-h-12">{t(lang, "consentCancel")}</button>
        </div>
      </div>
    </Panel>
  );
}
