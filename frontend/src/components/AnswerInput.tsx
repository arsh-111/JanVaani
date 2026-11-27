import { useState } from "react";
import type { Option } from "../lib/sessionMachine";
import { t, type Lang } from "../lib/i18n";

/** Typed answer for one question: option buttons for choice/yes-no, checkboxes for multi, text otherwise. */
export function AnswerInput({ fieldType, options, lang, onSubmit, initial }: {
  fieldType: string; options: Option[]; lang: Lang; onSubmit: (value: unknown) => void; initial?: unknown;
}) {
  const [text, setText] = useState(initial == null ? "" : String(initial));
  const [multi, setMulti] = useState<string[]>(Array.isArray(initial) ? (initial as string[]) : []);
  if ((fieldType === "choice" || fieldType === "yesno") && options.length) {
    return (
      <div className="flex flex-wrap gap-2">
        {options.map((o) => (
          <button key={o.value} type="button" onClick={() => onSubmit(o.value)}
            className="min-h-12 min-w-24 rounded-xl border-2 border-sky-700 bg-white px-4 text-base font-semibold text-sky-800 active:bg-sky-100">
            {o.labels?.[lang] ?? o.label}
          </button>
        ))}
      </div>
    );
  }
  if (fieldType === "multi") {
    return (
      <div className="flex flex-col gap-2">
        {options.map((o) => (
          <label key={o.value} className="flex min-h-12 items-center gap-3 rounded-xl border border-slate-300 bg-white px-3">
            <input type="checkbox" className="h-5 w-5" checked={multi.includes(o.value)}
              onChange={(e) => setMulti(e.target.checked ? [...multi, o.value] : multi.filter((v) => v !== o.value))} />
            {o.labels?.[lang] ?? o.label}
          </label>
        ))}
        <button type="button" disabled={!multi.length} onClick={() => onSubmit(multi)}
          className="min-h-12 rounded-xl bg-sky-700 px-4 font-semibold text-white disabled:opacity-40">{t(lang, "submitAnswer")}</button>
      </div>
    );
  }
  const inputMode = fieldType === "int" || fieldType === "number" || fieldType === "phone" ? "numeric" : "text";
  return (
    <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); if (text.trim()) onSubmit(text.trim()); }}>
      <input autoFocus value={text} onChange={(e) => setText(e.target.value)} inputMode={inputMode}
        type={fieldType === "date" ? "date" : "text"}
        className="min-h-12 flex-1 rounded-xl border border-slate-300 px-3 text-base" aria-label="answer" />
      <button className="min-h-12 rounded-xl bg-sky-700 px-4 font-semibold text-white">{t(lang, "submitAnswer")}</button>
    </form>
  );
}
