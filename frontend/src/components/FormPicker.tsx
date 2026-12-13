import { useMemo, useState } from "react";
import { t, type Lang } from "../lib/i18n";
import type { LibraryForm } from "./FormLibrary";
import { Panel, PanelHeader } from "./Panel";

type Texts = Partial<Record<Lang, string>>;
const txt = (x: Texts | undefined, lang: Lang) => x?.[lang] ?? x?.en ?? "";
const SEARCH_FROM = 6; // a search box once the list no longer fits on one phone screen

/** One line of facts about a form: question count and, for per-person forms, how many people it covers. */
function meta(f: LibraryForm, lang: Lang) {
  return [t(lang, "formQuestionsN", { n: f.question_count }), ...f.groups.map((g) => t(lang, "membersUpTo", { n: g.max ?? 1 }))].join(" · ");
}

function FormGlyph() {
  return (
    <span className="grid h-11 w-11 shrink-0 place-items-center rounded-xl bg-soft text-primary-dark" aria-hidden="true">
      <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
        <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z" /><path d="M14 3v5h5M9 13h6M9 17h4" />
      </svg>
    </span>
  );
}

/**
 * Idle screen: the form this interview will fill, shown as one card above Start, with "Change" to pick another
 * from the published library (a bottom sheet on phones). The worker always sees which form they are starting.
 */
export function FormPicker({ forms, formId, onChange, lang }: {
  forms: LibraryForm[]; formId: string | null; onChange: (id: string) => void; lang: Lang;
}) {
  const [open, setOpen] = useState(false);
  const current = forms.find((f) => f.form_id === formId) ?? forms[0];
  if (!current) return null;
  const many = forms.length > 1;
  const full = txt(current.title, lang);
  const short = txt(current.short_title, lang) || current.form_id;

  return (
    <>
      <div className="jw-card flex w-full max-w-md items-center gap-3 p-3 pl-4 text-left max-md:mb-3" data-testid="form-picker">
        <FormGlyph />
        <div className="min-w-0 flex-1">
          <div className="jw-label">{t(lang, "formYouFill")}</div>
          <div className="jw-serif truncate text-lg font-medium leading-snug" data-testid="form-current" title={full || short}>{short}</div>
          <div className="truncate text-xs text-muted">{meta(current, lang)}</div>
        </div>
        {many && (
          <button type="button" onClick={() => setOpen(true)} data-testid="form-change" aria-haspopup="dialog"
            aria-label={`${t(lang, "changeForm")}: ${t(lang, "chooseFormTitle")}`} className="jw-btn jw-outline min-h-11 shrink-0 px-4 text-sm">
            {t(lang, "changeForm")}
          </button>
        )}
      </div>
      {open && (
        <FormSheet forms={forms} formId={current.form_id} lang={lang} onClose={() => setOpen(false)}
          onPick={(id) => { onChange(id); setOpen(false); }} />
      )}
    </>
  );
}

function FormSheet({ forms, formId, lang, onPick, onClose }: {
  forms: LibraryForm[]; formId: string; lang: Lang; onPick: (id: string) => void; onClose: () => void;
}) {
  const [q, setQ] = useState("");
  const shown = useMemo(() => {
    const needle = q.trim().toLowerCase();
    if (!needle) return forms;
    // Match any language's wording, so a Marathi screen can still find a form by its English name.
    return forms.filter((f) => [f.form_id, ...Object.values(f.title), ...Object.values(f.short_title)]
      .some((s) => s?.toLowerCase().includes(needle)));
  }, [forms, q]);

  return (
    <Panel label={t(lang, "chooseFormTitle")} onClose={onClose} variant="drawer" width="sm:max-w-md" testId="form-sheet">
      <PanelHeader title={t(lang, "chooseFormTitle")} onClose={onClose} closeLabel={t(lang, "close")} />
      {forms.length >= SEARCH_FROM && (
        <div className="px-5 pt-3">
          <input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder={t(lang, "searchForms")}
            aria-label={t(lang, "searchForms")} className="jw-input" data-testid="form-search" data-autofocus />
        </div>
      )}
      <div className="flex-1 overflow-y-auto px-3 py-3" role="radiogroup" aria-label={t(lang, "chooseFormTitle")}>
        {shown.length === 0 && <p className="px-2 py-6 text-center text-sm text-muted" role="status">{t(lang, "noFormMatch", { q: q.trim() })}</p>}
        {shown.map((f) => {
          const on = f.form_id === formId;
          const short = txt(f.short_title, lang) || f.form_id;
          const full = txt(f.title, lang);
          return (
            <button key={f.form_id} type="button" role="radio" aria-checked={on} onClick={() => onPick(f.form_id)}
              data-testid={`pick-${f.form_id}`} {...(on && forms.length < SEARCH_FROM ? { "data-autofocus": true } : {})}
              className={`mb-2 flex w-full items-center gap-3 rounded-2xl border-[1.5px] p-3 text-left transition-colors ${
                on ? "border-primary bg-soft" : "border-line bg-surface hover:border-primary-soft"}`}>
              <FormGlyph />
              <span className="min-w-0 flex-1">
                <span className="flex flex-wrap items-center gap-1.5">
                  <span className="font-semibold leading-snug">{short}</span>
                  {f.default && <span className="jw-tag bg-bg text-muted">{t(lang, "formDefaultTag")}</span>}
                </span>
                {full && full !== short && <span className="block text-sm leading-snug text-muted">{full}</span>}
                <span className="mt-0.5 block text-xs text-muted">{meta(f, lang)}</span>
              </span>
              <span className={`grid h-6 w-6 shrink-0 place-items-center rounded-full border-[1.5px] ${on ? "border-primary bg-primary text-on-primary" : "border-line"}`}
                aria-hidden="true">
                {on && <svg viewBox="0 0 24 24" className="h-3.5 w-3.5" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round"><path d="M5 12l5 5 9-10" /></svg>}
              </span>
              {on && <span className="sr-only">{t(lang, "formSelectedTag")}</span>}
            </button>
          );
        })}
      </div>
    </Panel>
  );
}
