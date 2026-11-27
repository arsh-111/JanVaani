import React, { useEffect, useState } from "react";
import type { ManualEv, QuestionEv, ReaskEv } from "../lib/sessionMachine";
import { langName, t, type Lang } from "../lib/i18n";
import { AnswerInput } from "./AnswerInput";

/** AI re-ask modal: question + speaker icon (TTS) + pulsing mic; Skip / Type instead. Closes when a valid answer arrives. */
export function ReaskDialog({ reask, manual, question, lang, speaking, onSpeak, onSkip, onManual, children }: {
  reask: ReaskEv | null; manual: ManualEv | null; question: QuestionEv | null; lang: Lang; speaking: boolean;
  onSpeak: (text: string, lang?: Lang) => void; onSkip: (fieldId: string) => void; onManual: (fieldId: string, value: unknown) => void; children?: React.ReactNode;
}) {
  const [typing, setTyping] = useState(false);
  const active = reask ?? manual;
  useEffect(() => { setTyping(!!manual); }, [reask?.field_id, reask?.attempt, manual?.field_id]);
  if (!active) return null;
  const fieldId = active.field_id;
  const q = manual?.question ?? (question?.field_id === fieldId ? question : null);
  const title = manual ? t(lang, "manualTitle") : reask?.kind === "clarify" ? t(lang, "clarifyTitle") : t(lang, "reaskTitle");
  const options = reask?.kind === "clarify" ? reask.options : q?.options ?? reask?.options ?? [];
  const fieldType = reask?.kind === "clarify" ? "choice" : q?.field_type ?? "text";
  const sayText = manual ? manual.text : reask!.text; // spoken in the conversation language
  const sayLang = (active.lang ?? lang) as Lang;
  const translation = sayLang !== lang ? active.texts?.[lang] : undefined; // shown in the screen language

  return (
    <div className="fixed inset-0 z-40 flex items-end sm:items-center justify-center bg-slate-900/50 p-3" role="dialog" aria-modal="true" aria-label={title}>
      <div className="max-h-[95vh] w-full max-w-lg overflow-y-auto rounded-2xl bg-white p-5 shadow-2xl">
        <div className="flex items-start justify-between gap-3">
          <h2 className="text-lg font-bold text-slate-900">{title}</h2>
          {reask && <span className="text-xs text-slate-500">{t(lang, "attempt", { n: reask.attempt, max: reask.max_attempts })}</span>}
        </div>
        <div className="mt-3 flex items-start gap-3">
          <button type="button" onClick={() => onSpeak(sayText, sayLang)} aria-label="speak"
            className={`flex h-12 w-12 shrink-0 items-center justify-center rounded-full bg-sky-100 text-sky-800 ${speaking ? "ring-4 ring-sky-300" : ""}`}>
            <svg viewBox="0 0 24 24" className="h-6 w-6" fill="currentColor"><path d="M3 10v4h4l5 4V6L7 10H3zm13.5 2a4.5 4.5 0 0 0-2.5-4v8a4.5 4.5 0 0 0 2.5-4zM14 3.2v2.1a7 7 0 0 1 0 13.4v2.1a9 9 0 0 0 0-17.6z" /></svg>
          </button>
          <div>
            <p className="text-base text-slate-900" lang={sayLang}>{sayText}
              {sayLang !== lang && <span className="ml-2 rounded bg-slate-200 px-1.5 text-[10px] font-bold text-slate-700">{langName(sayLang)}</span>}</p>
            {translation && <p className="mt-1 text-sm text-slate-500" data-testid="reask-translation">↳ {translation}</p>}
            {reask?.message && reask.kind !== "clarify" && <p className="mt-1 text-sm text-rose-700">{reask.message}</p>}
          </div>
        </div>
        {!typing && !manual && (
          <div className="mt-5 flex flex-col items-center gap-2">
            <span className="relative flex h-16 w-16">
              <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-rose-400 opacity-60" />
              <span className="relative inline-flex h-16 w-16 items-center justify-center rounded-full bg-rose-600 text-white">
                <svg viewBox="0 0 24 24" className="h-8 w-8" fill="currentColor"><path d="M12 14a3 3 0 0 0 3-3V5a3 3 0 0 0-6 0v6a3 3 0 0 0 3 3zm5-3a5 5 0 0 1-10 0H5a7 7 0 0 0 6 6.9V21h2v-3.1A7 7 0 0 0 19 11h-2z" /></svg>
              </span>
            </span>
            <span className="text-sm text-slate-500">{t(lang, "listening")}</span>
          </div>
        )}
        {reask?.kind === "clarify" && !typing && (
          <div className="mt-4"><AnswerInput fieldType="choice" options={options} lang={lang} onSubmit={(v) => onManual(fieldId, v)} /></div>
        )}
        {(typing || manual) && (
          <div className="mt-4"><AnswerInput fieldType={fieldType} options={options} lang={lang} onSubmit={(v) => onManual(fieldId, v)} /></div>
        )}
        {!manual && children && <div className="mt-4">{children}</div>}
        <div className="mt-5 grid grid-cols-2 gap-2">
          <button type="button" onClick={() => onSkip(fieldId)} className="min-h-12 rounded-xl border border-slate-300 font-semibold text-slate-700">
            {t(lang, "skip")}
          </button>
          {!manual && (
            <button type="button" onClick={() => setTyping(true)} className="min-h-12 rounded-xl bg-slate-800 font-semibold text-white">
              {t(lang, "typeInstead")}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
