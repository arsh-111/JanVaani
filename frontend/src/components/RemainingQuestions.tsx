import { useMemo, useState } from "react";
import { Icon } from "./icons";
import type { FieldRef, Texts } from "../lib/sessionMachine";
import { t, type Lang } from "../lib/i18n";

export interface SectionCount { id: string; answered: number; total: number }

/** Listen mode: the questions not asked yet, grouped by form section (translated titles from the form), with
 *  per-section progress and a search box. Tapping a question opens it. */
export function RemainingQuestions({ remaining, sections, sectionTitles, lang, onPick }: {
  remaining: FieldRef[]; sections?: SectionCount[]; sectionTitles: Record<string, Texts>; lang: Lang;
  onPick: (fieldId: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const title = (id?: string) => (id ? sectionTitles[id]?.[lang] ?? sectionTitles[id]?.en ?? id : "");
  const groups = useMemo(() => {
    const q = query.trim().toLowerCase();
    const order = sections?.map((x) => x.id) ?? [];
    const by = new Map<string, FieldRef[]>();
    for (const r of remaining) {
      const label = (r.labels[lang] ?? r.labels.en ?? r.field_id).toLowerCase();
      if (q && !label.includes(q) && !title(r.section).toLowerCase().includes(q)) continue;
      const k = r.section ?? "";
      if (!by.has(k)) by.set(k, []);
      by.get(k)!.push(r);
      if (!order.includes(k)) order.push(k);
    }
    return order.filter((k) => by.has(k)).map((k) => ({ id: k, items: by.get(k)!, count: sections?.find((x) => x.id === k) }));
  }, [remaining, sections, query, lang]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!remaining.length) return null;
  return (
    <div className="mt-2">
      <button onClick={() => setOpen(!open)} className="min-h-11 text-sm font-semibold text-primary-dark" aria-expanded={open}>
        <Icon name={open ? "chevronDown" : "chevronRight"} className="mr-1 inline h-4 w-4 align-[-3px]" />{t(lang, "remainingQs", { n: remaining.length })}
      </button>
      {open && (
        <div className="mt-1 flex flex-col gap-3">
          <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder={t(lang, "searchQuestions")}
            aria-label={t(lang, "searchQuestions")} className="jw-input min-h-11 text-sm" data-testid="question-search" />
          {groups.map((g) => (
            <section key={g.id} data-testid="question-group">
              <div className="mb-1.5 flex items-center justify-between gap-2">
                <h3 className="jw-label">{title(g.id)}</h3>
                {g.count && <span className="jw-tag bg-line text-ink">{t(lang, "sectionProgress", { answered: g.count.answered, total: g.count.total })}</span>}
              </div>
              <div className="flex flex-wrap gap-1.5">
                {g.items.map((r) => (
                  <button key={r.field_id} onClick={() => onPick(r.field_id)} data-testid="remaining-item"
                    className="min-h-10 rounded-full border-[1.5px] border-line bg-surface px-3 text-left text-xs hover:border-primary-soft">
                    {r.labels[lang] ?? r.labels.en ?? r.field_id}
                  </button>
                ))}
              </div>
            </section>
          ))}
          {!groups.length && <p className="text-sm text-muted">—</p>}
        </div>
      )}
    </div>
  );
}
