import { useEffect, useRef } from "react";
import { badgeFor, type Message, type Texts } from "../lib/sessionMachine";
import { t, type Lang } from "../lib/i18n";

const STYLE: Record<string, string> = {
  asha: "bg-sky-50 border-sky-300 self-start",
  family: "bg-white border-slate-300 self-end",
  janwani: "bg-amber-50 border-amber-200 self-start",
  filler: "bg-transparent border-transparent self-center",
};
const BADGE: Record<string, string> = {
  green: "bg-emerald-100 text-emerald-800", amber: "bg-amber-100 text-amber-800", red: "bg-rose-100 text-rose-800",
};

export function ConfidenceBadge({ value }: { value?: number | null }) {
  const b = badgeFor(value);
  if (b === "none") return null;
  return <span className={`ml-2 rounded px-1.5 py-0.5 text-[11px] font-semibold ${BADGE[b]}`}>{Math.round((value ?? 0) * 100)}%</span>;
}

/** Detected language of an utterance, e.g. "MR" or "HI+EN" (code-mixed). */
export function LangTag({ tag, mixed }: { tag?: string; mixed?: boolean }) {
  if (!tag || tag === "?") return null;
  return (
    <span data-testid="lang-tag" title={mixed ? "code-mixed" : "detected language"}
      className={`ml-2 rounded px-1.5 py-0.5 text-[10px] font-bold ${mixed ? "bg-fuchsia-100 text-fuchsia-800" : "bg-slate-200 text-slate-700"}`}>
      {tag}
    </span>
  );
}

export function Conversation({ messages, partial, lang, fieldLabels = {}, onRelabel }: {
  messages: Message[]; partial: string | null; lang: Lang;
  fieldLabels?: Record<string, Texts>; onRelabel?: (tid: number, speaker: "asha" | "family") => void;
}) {
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => { end.current?.scrollIntoView?.({ behavior: "smooth", block: "nearest" }); }, [messages.length, partial]);
  const label = (s: string) => t(lang, s === "asha" ? "asha" : s === "family" ? "family" : "janwani");
  const fl = (fid?: string | null, own?: Texts) => (fid ? (own ?? fieldLabels[fid])?.[lang] ?? fid : "");
  return (
    <div className="h-80 overflow-y-auto rounded-xl border border-slate-200 bg-slate-100/60 p-3 flex flex-col gap-2" aria-live="polite">
      {messages.length === 0 && !partial && <p className="text-slate-400 text-sm m-auto">…</p>}
      {messages.map((m) => {
        if (m.speaker === "filler") {
          return <div key={m.id} className="self-center text-xs italic text-slate-400" data-testid="filler">“{m.text}”</div>;
        }
        // Spoken prompts keep the language they were spoken in, with a translation in the screen language.
        // Extracted values (no spoken language) are simply shown in the screen language.
        const spoken = m.speaker === "janwani" && m.lang;
        const main = spoken || m.speaker !== "janwani" ? m.text : m.texts?.[lang] ?? m.text;
        const translation = spoken && m.lang !== lang ? m.texts?.[lang] : undefined;
        const canFix = onRelabel && m.tid != null && (m.speaker === "asha" || m.speaker === "family");
        return (
          <div key={m.id} data-testid={`msg-${m.speaker}`}
            className={`max-w-[85%] rounded-xl border px-3 py-2 text-[15px] ${STYLE[m.speaker]}`}>
            <div className="flex flex-wrap items-center text-[11px] font-semibold uppercase tracking-wide text-slate-500">
              {canFix ? (
                <button type="button" title={t(lang, "tapToFix")} data-testid="speaker-toggle"
                  onClick={() => onRelabel!(m.tid!, m.speaker === "asha" ? "family" : "asha")}
                  className={`-my-1 min-h-8 rounded-full px-2 underline decoration-dotted underline-offset-2 ${m.speaker === "asha" ? "text-sky-800" : "text-slate-700"}`}>
                  {label(m.speaker)} ⇄
                </button>
              ) : <span>{label(m.speaker)}</span>}
              {m.speaker !== "janwani" && <LangTag tag={m.langTag} mixed={m.mixed} />}
              {m.speaker === "janwani" && spoken && <LangTag tag={String(m.lang).toUpperCase()} />}
              {m.speaker !== "janwani" || m.badge ? <ConfidenceBadge value={m.confidence} /> : null}
            </div>
            <div className="text-slate-900">{main}</div>
            {translation && <div className="mt-0.5 text-[13px] text-slate-500" data-testid="translation">↳ {translation}</div>}
            {m.speaker === "asha" && m.askedField && (
              <div className="mt-1 inline-block rounded bg-sky-100 px-1.5 py-0.5 text-[11px] font-semibold text-sky-900" data-testid="asked-chip">
                ❓ {fl(m.askedField)}
              </div>
            )}
            {m.speaker === "family" && m.mappedTo && !m.unmapped && (
              <div className="mt-1 inline-block rounded bg-emerald-50 px-1.5 py-0.5 text-[11px] font-semibold text-emerald-900" data-testid="mapped-chip">
                → {fl(m.mappedTo)}{m.volunteered ? ` · ${t(lang, "volunteered")}` : ""}
              </div>
            )}
            {m.speaker === "family" && m.unmapped && (
              <div className="mt-1 inline-block rounded bg-slate-200 px-1.5 py-0.5 text-[11px] text-slate-600" data-testid="unmapped-chip">
                {t(lang, "notMapped")}
              </div>
            )}
            {m.speaker === "janwani" && m.fieldLabels && (
              <div className="mt-0.5 text-[11px] text-amber-900/80">{t(lang, "answerFor")}: {fl(m.mappedTo, m.fieldLabels)}</div>
            )}
          </div>
        );
      })}
      {partial && (
        <div className="max-w-[85%] self-center rounded-xl border border-dashed border-slate-300 bg-white/70 px-3 py-2 text-[15px] text-slate-400 italic">
          <div className="text-[11px] font-semibold uppercase tracking-wide">…</div>
          {partial}
        </div>
      )}
      <div ref={end} />
    </div>
  );
}
