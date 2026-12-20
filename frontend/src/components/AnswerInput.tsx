import { useCallback, useState } from "react";
import type { Option } from "../lib/sessionMachine";
import { t, type Lang } from "../lib/i18n";

/** Typed answer for one question: option buttons for choice/yes-no, checkboxes for multi, text otherwise. */
export function AnswerInput({ fieldType, options, lang, onSubmit, initial }: {
  fieldType: string; options: Option[]; lang: Lang; onSubmit: (value: unknown) => void; initial?: unknown;
}) {
  const [text, setText] = useState(initial == null ? "" : String(initial));
  const [multi, setMulti] = useState<string[]>(Array.isArray(initial) ? (initial as string[]) : []);
  // Focus the text input once when it mounts (stable callback ref).
  const focusOnMount = useCallback((el: HTMLInputElement | null) => { el?.focus(); }, []);
  if ((fieldType === "choice" || fieldType === "yesno") && options.length) {
    return (
      <div className="flex flex-wrap gap-2">
        {options.map((o) => (
          <button key={o.value} type="button" onClick={() => onSubmit(o.value)}
            className="jw-btn jw-outline min-h-12 min-w-24 bg-surface px-5 text-base">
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
          <label key={o.value} className="flex min-h-12 items-center gap-3 rounded-xl border-[1.5px] border-line bg-surface px-3 hover:border-primary-soft">
            <input type="checkbox" className="h-5 w-5 accent-primary" checked={multi.includes(o.value)}
              onChange={(e) => setMulti(e.target.checked ? [...multi, o.value] : multi.filter((v) => v !== o.value))} />
            {o.labels?.[lang] ?? o.label}
          </label>
        ))}
        <button type="button" disabled={!multi.length} onClick={() => onSubmit(multi)}
          className="jw-btn jw-primary min-h-12">{t(lang, "submitAnswer")}</button>
      </div>
    );
  }
  const inputMode = ["int", "number", "phone", "pincode", "abha_number", "lgd_code"].includes(fieldType) ? "numeric" : fieldType === "email" ? "email" : "text";
  return (
    <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); if (text.trim()) onSubmit(text.trim()); }}>
      <input ref={focusOnMount} value={text} onChange={(e) => setText(e.target.value)} inputMode={inputMode}
        type={fieldType === "date" ? "date" : "text"}
        className="jw-input min-w-0 flex-1" aria-label="answer" />
      <button type="submit" className="jw-btn jw-primary min-h-12 shrink-0">{t(lang, "submitAnswer")}</button>
    </form>
  );
}
