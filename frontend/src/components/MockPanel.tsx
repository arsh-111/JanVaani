import { useState } from "react";
import { Icon } from "./icons";
import { LANGS, t, type Lang } from "../lib/i18n";

export interface Fixtures {
  samples: Record<string, Partial<Record<Lang, string[]>>>;
  wrong: Record<string, string[]>;
  mixed?: Record<string, string[] | string>;
  asha?: Record<string, Partial<Record<Lang, string[]>> | string>;
  bursts?: Partial<Record<Lang, string[]>>;
  demo_script: Record<string, string[] | string>;
}

/** Mock STT input: pick a canned utterance or type one; it is streamed back as partial + final transcripts.
 *  Samples in the active conversation language come first; other languages and code-mixed speech let you
 *  demo the respondent switching language mid-interview. */
export function MockPanel({ fixtures, fieldId, lang, convLang, onSay, autoplay, setAutoplay, disabled, ashaLines }: {
  fixtures: Fixtures | null; fieldId: string | null; lang: Lang; convLang: Lang; onSay: (text: string) => void;
  /** Listen mode: things the ASHA could say next (the question in form wording + a natural paraphrase) */
  ashaLines?: string[];
  autoplay: boolean; setAutoplay: (v: boolean) => void; disabled: boolean;
}) {
  const [text, setText] = useState("");
  const [showOther, setShowOther] = useState(false);
  const bursts = fixtures?.bursts?.[convLang] ?? [];
  const byLang = fieldId && fixtures ? fixtures.samples[fieldId] ?? {} : {};
  const samples = byLang[convLang] ?? byLang.en ?? [];
  const wrong = fieldId && fixtures ? fixtures.wrong[fieldId] ?? [] : [];
  const mixedRaw = fieldId && fixtures?.mixed ? fixtures.mixed[fieldId] : undefined;
  const mixed = Array.isArray(mixedRaw) ? mixedRaw : [];
  const other = LANGS.filter((l) => l.code !== convLang).flatMap((l) => (byLang[l.code] ?? []).map((s) => ({ s, tag: l.code.toUpperCase() })));
  const chip = "min-h-11 rounded-full border-[1.5px] bg-surface px-4 text-left text-[15px] hover:border-primary-soft disabled:opacity-40";
  return (
    <div className="rounded-2xl border-[1.5px] border-dashed border-line bg-surface/60 p-3">
      <div className="mb-2 flex items-center justify-between gap-2">
        <span className="jw-label">{ashaLines ? "Mock" : t(lang, "pickUtterance")}</span>
        <label className="flex min-h-11 items-center gap-2 text-sm text-ink">
          <input type="checkbox" className="h-5 w-5 accent-primary" checked={autoplay} onChange={(e) => setAutoplay(e.target.checked)} />
          {t(lang, "autoplay")}
        </label>
      </div>
      {bursts.length > 0 && (
        <div className="mb-3">
          <div className="jw-label mb-1 text-primary-dark">{t(lang, "burstDemo")}</div>
          <div className="flex flex-col gap-2">
            {bursts.map((sample) => (
              <button key={sample} type="button" lang={convLang} data-testid="burst-chip" disabled={disabled}
                onClick={() => onSay(sample)} className={`${chip} border-primary-soft py-2 text-ink`}>
                {sample}
              </button>
            ))}
          </div>
        </div>
      )}
      {ashaLines && ashaLines.length > 0 && (
        <>
          <div className="jw-label mb-1 text-primary-dark">{t(lang, "ashaSays")}</div>
          <div className="mb-2 flex flex-wrap gap-2">
            {ashaLines.map((s) => (
              <button key={"asha" + s} type="button" data-testid="asha-chip" disabled={disabled} onClick={() => onSay(s)}
                className={`${chip} border-line text-primary-dark`}>{s}</button>
            ))}
          </div>
        </>
      )}
      {ashaLines && fieldId && <div className="jw-label mb-1">{t(lang, "familySays")}</div>}
      <div className="mb-2 flex flex-wrap gap-2">
        {samples.map((s) => (
          <button key={s} type="button" data-testid="sample-chip" disabled={disabled} onClick={() => onSay(s)}
            className={`${chip} border-line text-ink`}>{s}</button>
        ))}
        {wrong.map((s) => (
          <button key={s} type="button" data-testid="wrong-chip" disabled={disabled} onClick={() => onSay(s)} title="wrong / noisy answer"
            className={`${chip} border-bad text-bad-ink`}><Icon name="cross" className="mr-1 inline h-3.5 w-3.5 align-[-2px]" />{s}</button>
        ))}
      </div>
      {(other.length > 0 || mixed.length > 0) && (
        <div className="mb-2">
          <button type="button" onClick={() => setShowOther(!showOther)} className="min-h-11 text-sm font-semibold text-primary-dark" aria-expanded={showOther}>
            <Icon name={showOther ? "chevronDown" : "chevronRight"} className="mr-1 inline h-4 w-4 align-[-3px]" />{t(lang, "otherLangs")}
          </button>
          {showOther && (
            <div className="flex flex-wrap gap-2">
              {other.map(({ s, tag }) => (
                <button key={tag + s} type="button" data-testid="other-lang-chip" disabled={disabled} onClick={() => onSay(s)}
                  className={`${chip} border-line text-ink`}><b className="mr-1 text-[10px] text-muted">{tag}</b>{s}</button>
              ))}
              {mixed.map((s) => (
                <button key={"mix" + s} type="button" data-testid="mixed-chip" disabled={disabled} onClick={() => onSay(s)}
                  className={`${chip} border-line text-ink`}><b className="mr-1 text-[10px]">MIX</b>{s}</button>
              ))}
            </div>
          )}
        </div>
      )}
      <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); if (text.trim()) { onSay(text.trim()); setText(""); } }}>
        <input value={text} onChange={(e) => setText(e.target.value)} placeholder={t(lang, "typeUtterance")} disabled={disabled}
          className="jw-input min-w-0 flex-1" aria-label="utterance" />
        <button type="submit" disabled={disabled} className="jw-btn jw-primary min-h-12 shrink-0">{t(lang, "say")}</button>
      </form>
    </div>
  );
}
