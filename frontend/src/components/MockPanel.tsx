import { useState } from "react";
import { LANGS, t, type Lang } from "../lib/i18n";

export interface Fixtures {
  samples: Record<string, Partial<Record<Lang, string[]>>>;
  wrong: Record<string, string[]>;
  mixed?: Record<string, string[] | string>;
  asha?: Record<string, Partial<Record<Lang, string[]>> | string>;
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
  const byLang = fieldId && fixtures ? fixtures.samples[fieldId] ?? {} : {};
  const samples = byLang[convLang] ?? byLang.en ?? [];
  const wrong = fieldId && fixtures ? fixtures.wrong[fieldId] ?? [] : [];
  const mixedRaw = fieldId && fixtures?.mixed ? fixtures.mixed[fieldId] : undefined;
  const mixed = Array.isArray(mixedRaw) ? mixedRaw : [];
  const other = LANGS.filter((l) => l.code !== convLang).flatMap((l) => (byLang[l.code] ?? []).map((s) => ({ s, tag: l.code.toUpperCase() })));
  const chip = "min-h-12 rounded-full bg-white px-4 text-[15px] shadow-sm ring-1 disabled:opacity-40";
  return (
    <div className="rounded-xl border-2 border-dashed border-violet-300 bg-violet-50 p-3">
      <div className="mb-2 flex items-center justify-between gap-2">
        <span className="text-xs font-semibold uppercase tracking-wide text-violet-800">{ashaLines ? "🎭 Mock" : t(lang, "pickUtterance")}</span>
        <label className="flex min-h-12 items-center gap-2 text-sm text-violet-900">
          <input type="checkbox" className="h-5 w-5" checked={autoplay} onChange={(e) => setAutoplay(e.target.checked)} />
          {t(lang, "autoplay")}
        </label>
      </div>
      {ashaLines && ashaLines.length > 0 && (
        <>
          <div className="mb-1 text-[11px] font-bold uppercase tracking-wide text-sky-800">{t(lang, "ashaSays")}</div>
          <div className="mb-2 flex flex-wrap gap-2">
            {ashaLines.map((s) => (
              <button key={"asha" + s} type="button" data-testid="asha-chip" disabled={disabled} onClick={() => onSay(s)}
                className={`${chip} text-sky-900 ring-sky-300`}>🗨 {s}</button>
            ))}
          </div>
        </>
      )}
      {ashaLines && fieldId && <div className="mb-1 text-[11px] font-bold uppercase tracking-wide text-slate-600">{t(lang, "familySays")}</div>}
      <div className="mb-2 flex flex-wrap gap-2">
        {samples.map((s) => (
          <button key={s} type="button" data-testid="sample-chip" disabled={disabled} onClick={() => onSay(s)}
            className={`${chip} text-violet-900 ring-violet-200`}>{s}</button>
        ))}
        {wrong.map((s) => (
          <button key={s} type="button" data-testid="wrong-chip" disabled={disabled} onClick={() => onSay(s)} title="wrong / noisy answer"
            className={`${chip} text-rose-700 ring-rose-200`}>✗ {s}</button>
        ))}
      </div>
      {(other.length > 0 || mixed.length > 0) && (
        <div className="mb-2">
          <button type="button" onClick={() => setShowOther(!showOther)} className="min-h-12 text-sm font-semibold text-violet-800" aria-expanded={showOther}>
            {showOther ? "▾" : "▸"} {t(lang, "otherLangs")}
          </button>
          {showOther && (
            <div className="flex flex-wrap gap-2">
              {other.map(({ s, tag }) => (
                <button key={tag + s} type="button" data-testid="other-lang-chip" disabled={disabled} onClick={() => onSay(s)}
                  className={`${chip} text-slate-800 ring-slate-300`}><b className="mr-1 text-[10px] text-slate-500">{tag}</b>{s}</button>
              ))}
              {mixed.map((s) => (
                <button key={"mix" + s} type="button" data-testid="mixed-chip" disabled={disabled} onClick={() => onSay(s)}
                  className={`${chip} text-fuchsia-800 ring-fuchsia-200`}><b className="mr-1 text-[10px]">MIX</b>{s}</button>
              ))}
            </div>
          )}
        </div>
      )}
      <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); if (text.trim()) { onSay(text.trim()); setText(""); } }}>
        <input value={text} onChange={(e) => setText(e.target.value)} placeholder={t(lang, "typeUtterance")} disabled={disabled}
          className="min-h-12 flex-1 rounded-xl border border-violet-200 px-3" aria-label="utterance" />
        <button disabled={disabled} className="min-h-12 rounded-xl bg-violet-700 px-4 font-semibold text-white disabled:opacity-40">{t(lang, "say")}</button>
      </form>
    </div>
  );
}
