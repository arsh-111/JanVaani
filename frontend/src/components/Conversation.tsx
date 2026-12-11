import { useEffect, useRef } from "react";
import { Icon } from "./icons";
import { badgeFor, type Message, type Texts } from "../lib/sessionMachine";
import { t, type Lang } from "../lib/i18n";

const STYLE: Record<string, string> = {
  asha: "bg-surface border-line self-start rounded-[18px_18px_18px_4px]",
  family: "bg-soft border-line self-end rounded-[18px_18px_4px_18px]",
  JanVaani: "bg-rv/50 border-rv self-start rounded-[18px_18px_18px_4px]",
  filler: "bg-transparent border-transparent self-center",
};
const BADGE: Record<string, string> = { green: "bg-ok text-ok-ink", amber: "bg-rv text-rv-ink", red: "bg-bad text-bad-ink" };

/** Confidence from the backend. High = soft green %; amber/red = "Needs a look" (when a screen language is given). */
export function ConfidenceBadge({ value, lang }: { value?: number | null; lang?: Lang }) {
  const b = badgeFor(value);
  if (b === "none") return null;
  const pct = `${Math.round((value ?? 0) * 100)}%`;
  return <span className={`jw-tag ml-2 ${BADGE[b]}`} data-testid="confidence-tag">{lang && b !== "green" ? `${t(lang, "needsLook")} · ${pct}` : pct}</span>;
}

/** Detected language of an utterance, e.g. "MR" or "HI+EN" (code-mixed). */
export function LangTag({ tag, mixed }: { tag?: string; mixed?: boolean }) {
  if (!tag || tag === "?") return null;
  return (
    <span data-testid="lang-tag" title={mixed ? "code-mixed" : "detected language"}
      className={`ml-2 rounded-full px-2 py-0.5 text-[10px] font-bold ${mixed ? "bg-soft text-ink" : "bg-line text-ink"}`}>
      {tag}
    </span>
  );
}

export function Conversation({ messages, partial, lang, fieldLabels = {}, onRelabel, className = "h-80" }: {
  messages: Message[]; partial: string | null; lang: Lang;
  fieldLabels?: Record<string, Texts>; onRelabel?: (tid: number, speaker: "asha" | "family") => void; className?: string;
}) {
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => { end.current?.scrollIntoView?.({ behavior: "smooth", block: "nearest" }); }, [messages.length, partial]);
  const label = (s: string) => t(lang, s === "asha" ? "asha" : s === "family" ? "family" : "JanVaani");
  const fl = (fid?: string | null, own?: Texts) => (fid ? (own ?? fieldLabels[fid])?.[lang] ?? fid : "");
  return (
    <div className={`flex flex-col gap-2.5 overflow-y-auto p-4 ${className}`} aria-live="polite">
      {messages.length === 0 && !partial && <p className="m-auto text-sm text-muted">…</p>}
      {messages.map((m) => {
        if (m.speaker === "filler") {
          return <div key={m.id} className="self-center text-xs italic text-muted" data-testid="filler">“{m.text}”</div>;
        }
        // Spoken prompts keep the language they were spoken in, with a translation in the screen language.
        // Extracted values (no spoken language) are simply shown in the screen language.
        const spoken = m.speaker === "JanVaani" && m.lang;
        const main = spoken || m.speaker !== "JanVaani" ? m.text : m.texts?.[lang] ?? m.text;
        const translation = spoken && m.lang !== lang ? m.texts?.[lang] : undefined;
        const canFix = onRelabel && m.tid != null && (m.speaker === "asha" || m.speaker === "family");
        const mappedFields = m.mappedFields ?? (m.burst || !m.mappedTo ? [] : [m.mappedTo]);
        return (
          <div key={m.id} data-testid={`msg-${m.speaker}`}
            className={`jw-fade max-w-[85%] border-[1.5px] px-4 py-2.5 text-[15px] leading-relaxed ${STYLE[m.speaker]}`}>
            <div className="flex flex-wrap items-center text-[11px] font-semibold uppercase tracking-wide text-muted">
              {canFix ? (
                <button type="button" title={t(lang, "tapToFix")} data-testid="speaker-toggle"
                  onClick={() => onRelabel!(m.tid!, m.speaker === "asha" ? "family" : "asha")}
                  className={`-my-1 -ml-2 min-h-8 rounded-full px-2 underline decoration-dotted underline-offset-2 hover:bg-bg ${m.speaker === "asha" ? "text-primary-dark" : "text-ink"}`}>
                  {label(m.speaker)}<Icon name="swap" className="ml-1 inline h-3.5 w-3.5 align-[-2px]" />
                </button>
              ) : <span>{label(m.speaker)}</span>}
              {m.speaker !== "JanVaani" && <LangTag tag={m.langTag} mixed={m.mixed} />}
              {m.speaker === "JanVaani" && spoken && <LangTag tag={String(m.lang).toUpperCase()} />}
              {m.speaker !== "JanVaani" || m.badge ? <ConfidenceBadge value={m.confidence} lang={lang} /> : null}
            </div>
            <div className="text-ink">{main}</div>
            {translation && <div className="mt-0.5 flex inline-flex items-start gap-1 text-[13px] text-muted" data-testid="translation"><Icon name="translation" className="mt-[3px] h-3.5 w-3.5 shrink-0" /><span>{translation}</span></div>}
            {m.speaker === "asha" && m.askedField && (
              <div className="jw-tag mt-1.5 bg-line text-ink" data-testid="asked-chip">{fl(m.askedField)}</div>
            )}
            {m.speaker === "family" && !m.unmapped && mappedFields.length > 0 && (
              <div className="mt-1.5 flex flex-wrap gap-1.5">
                {mappedFields.map((fid) => (
                  <span key={fid} className="jw-tag bg-ok text-ok-ink" data-testid="mapped-chip">
                    <Icon name="chevronRight" className="-ml-1 h-3.5 w-3.5" />{fl(fid)}{m.volunteered || (m.burst && fid !== m.mappedTo) ? ` · ${t(lang, "volunteered")}` : ""}
                  </span>
                ))}
              </div>
            )}
            {m.speaker === "family" && m.unmapped && (
              <div className="jw-tag mt-1.5 bg-line font-normal text-muted" data-testid="unmapped-chip">{t(lang, "notMapped")}</div>
            )}
            {m.speaker === "JanVaani" && m.fieldLabels && (
              <div className="mt-0.5 text-[11px] text-rv-ink">{t(lang, "answerFor")}: {fl(m.mappedTo, m.fieldLabels)}</div>
            )}
          </div>
        );
      })}
      {partial && (
        <div className="max-w-[85%] self-center rounded-2xl border-[1.5px] border-dashed border-line bg-surface/70 px-4 py-2 text-[15px] italic text-muted">
          <div className="text-[11px] font-semibold uppercase tracking-wide">…</div>
          {partial}
        </div>
      )}
      <div ref={end} />
    </div>
  );
}
