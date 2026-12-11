import React, { useEffect, useState } from "react";
import { Icon } from "./icons";
import type { ManualEv, QuestionEv, ReaskEv } from "../lib/sessionMachine";
import { langName, t, type Lang } from "../lib/i18n";
import { AnswerInput } from "./AnswerInput";
import { Panel } from "./Panel";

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
    <Panel label={title} z="z-40" width="max-w-lg" testId="reask-dialog">
      <div className="overflow-y-auto p-6">
        <div className="flex items-start justify-between gap-3">
          <h2 className="jw-serif text-[22px] font-medium leading-tight">{title}</h2>
          {reask && <span className="jw-tag bg-line text-ink">{t(lang, "attempt", { n: reask.attempt, max: reask.max_attempts })}</span>}
        </div>
        <div className="mt-3 flex items-start gap-3">
          <button type="button" onClick={() => onSpeak(sayText, sayLang)} aria-label="speak"
            className={`flex h-12 w-12 shrink-0 items-center justify-center rounded-full border-[1.5px] border-line bg-bg text-primary-dark hover:border-primary-soft ${speaking ? "ring-4 ring-line" : ""}`}>
            <svg viewBox="0 0 24 24" className="h-6 w-6" fill="currentColor"><path d="M3 10v4h4l5 4V6L7 10H3zm13.5 2a4.5 4.5 0 0 0-2.5-4v8a4.5 4.5 0 0 0 2.5-4zM14 3.2v2.1a7 7 0 0 1 0 13.4v2.1a9 9 0 0 0 0-17.6z" /></svg>
          </button>
          <div>
            <p className="jw-serif text-lg leading-snug" lang={sayLang}>{sayText}
              {sayLang !== lang && <span className="jw-tag ml-2 bg-line font-sans text-[10px] text-ink">{langName(sayLang)}</span>}</p>
            {translation && <p className="mt-1 flex inline-flex items-start gap-1 text-sm text-muted" data-testid="reask-translation"><Icon name="translation" className="mt-[3px] h-3.5 w-3.5 shrink-0" /><span>{translation}</span></p>}
            {reask?.message && reask.kind !== "clarify" && <p className="mt-1 text-sm text-bad-ink">{reask.message}</p>}
          </div>
        </div>
        {!typing && !manual && (
          <div className="mt-5 flex flex-col items-center gap-2">
            <span className="relative flex h-16 w-16">
              <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-primary-soft opacity-60" />
              <span className="relative inline-flex h-16 w-16 items-center justify-center rounded-full bg-primary text-on-primary">
                <svg viewBox="0 0 24 24" className="h-8 w-8" fill="currentColor"><path d="M12 14a3 3 0 0 0 3-3V5a3 3 0 0 0-6 0v6a3 3 0 0 0 3 3zm5-3a5 5 0 0 1-10 0H5a7 7 0 0 0 6 6.9V21h2v-3.1A7 7 0 0 0 19 11h-2z" /></svg>
              </span>
            </span>
            <span className="text-sm text-muted">{t(lang, "listening")}</span>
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
          <button type="button" onClick={() => onSkip(fieldId)} className="jw-btn jw-ghost min-h-12">
            {t(lang, "skip")}
          </button>
          {!manual && (
            <button type="button" onClick={() => setTyping(true)} className="jw-btn jw-primary min-h-12">
              {t(lang, "typeInstead")}
            </button>
          )}
        </div>
      </div>
    </Panel>
  );
}
