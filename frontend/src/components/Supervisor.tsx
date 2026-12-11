import { useEffect, useState } from "react";
import { api, pdfUrl } from "../lib/api";
import { t, type Key, type Lang } from "../lib/i18n";
import { LoginActivity } from "./LoginActivity";
import { AshaEmails } from "./AshaEmails";
import { ExportPanel } from "./ExportPanel";
import { FormLibrary } from "./FormLibrary";
import { SpeechStatus } from "./SpeechStatus";
import { authError } from "../lib/password";
import { Panel } from "./Panel";
import { SupervisorReview } from "./SupervisorReview";
import { Icon, type IconName } from "./icons";
import { SectionHeader } from "./SectionHeader";

interface Row {
  id: string; status: string; flags: string[]; name: string | null; asha: string; score: number | null; created_at: string;
  locked: boolean; to_review?: number; draft?: boolean;
}
type View = "review" | "all" | "drafts";
/** Rows per request; "Show more" asks for the next page after the last row shown. */
export const PAGE = 50;
const pageUrl = (view: View, after?: Row) =>
  `/api/records?view=${view}&limit=${PAGE}` + (after ? `&before=${encodeURIComponent(after.created_at)}&before_id=${encodeURIComponent(after.id)}` : "");
type Section = "interviews" | "forms" | "export" | "team" | "activity";
const SECTIONS: { id: Section; label: Key; help: Key; icon: IconName }[] = [
  { id: "interviews", label: "navInterviews", help: "interviewsHelp", icon: "interviews" },
  { id: "forms", label: "navForms", help: "formLibraryHelp", icon: "forms" },
  { id: "export", label: "navExport", help: "exportHelp", icon: "export" },
  { id: "team", label: "navTeam", help: "teamHelp", icon: "team" },
  { id: "activity", label: "navActivity", help: "activityHelp", icon: "activity" },
];
const sectionFromHash = (): Section => {
  const h = location.hash.replace(/^#/, "");
  return SECTIONS.some((x) => x.id === h) ? (h as Section) : "interviews";
};

/** The section in the URL (#forms, #export...): refresh and the browser's Back button keep the supervisor's place. */
function useSection(): Section {
  const [section, setSection] = useState<Section>(sectionFromHash);
  useEffect(() => {
    const on = () => setSection(sectionFromHash());
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return section;
}

export function Supervisor({ lang }: { lang: Lang }) {
  const [rows, setRows] = useState<Row[]>([]);
  const [more, setMore] = useState(false);
  const [view, setView] = useState<View>("review");
  const [open, setOpen] = useState<Row | null>(null);
  const [removing, setRemoving] = useState<Row | null>(null);
  const [removeError, setRemoveError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const section = useSection();
  const [toReview, setToReview] = useState(0);
  const [drafts, setDrafts] = useState(0);
  const confirmRemove = async () => {
    if (!removing) return;
    setBusy(true); setRemoveError(null);
    try {
      await api(`/api/records/${removing.id}`, { method: "DELETE" });
      setRemoving(null);
      load();
    } catch (e) { setRemoveError(authError(lang, e)); } finally { setBusy(false); }
  };
  const load = () => {
    void api<Row[]>(pageUrl(view)).then((r) => { setRows(r); setMore(r.length === PAGE); }).catch(() => { setRows([]); setMore(false); });
    void api<{ review?: number }>("/api/records/counts").then((c) => setToReview(c?.review ?? 0)).catch(() => setToReview(0));
  };
  const loadMore = () => {
    const last = rows[rows.length - 1];
    if (!last) return;
    void api<Row[]>(pageUrl(view, last)).then((r) => { setRows((cur) => [...cur, ...r]); setMore(r.length === PAGE); }).catch(() => setMore(false));
  };
  useEffect(load, [view]); // eslint-disable-line react-hooks/exhaustive-deps
  // backend codes (statuses, flags) shown in the screen language; unknown codes as they are
  const known = (prefix: string, v: string) => { const k = `${prefix}${v}` as Key; const s = t(lang, k); return s === k ? v : s; };
  const current = SECTIONS.find((x) => x.id === section)!;
  const badge: Partial<Record<Section, number>> = { interviews: toReview, forms: drafts };
  return (
    <section className="jw-fade mx-auto grid w-full max-w-6xl grid-cols-[minmax(0,1fr)] items-start gap-5 px-4 py-5 lg:grid-cols-[220px_minmax(0,1fr)] lg:gap-8 lg:px-6">
      <nav aria-label={t(lang, "supervisorNav")} className="min-w-0 lg:sticky lg:top-24" data-testid="supervisor-nav">
        <ul className="-mx-4 flex gap-1 overflow-x-auto px-4 pb-1 lg:mx-0 lg:flex-col lg:overflow-visible lg:px-0">
          {SECTIONS.map((x) => {
            const on = x.id === section;
            return (
              <li key={x.id} className="shrink-0">
                <a href={`#${x.id}`} aria-current={on ? "page" : undefined} data-testid={`nav-${x.id}`}
                  className={`flex min-h-11 items-center gap-3 rounded-xl px-3 text-sm font-semibold transition-colors ${
                    on ? "bg-primary text-on-primary" : "text-ink hover:bg-soft"}`}>
                  <Icon name={x.icon} />
                  <span className="flex-1 whitespace-nowrap">{t(lang, x.label)}</span>
                  {!!badge[x.id] && <span className={`jw-tag ${on ? "bg-surface text-ink" : "bg-rv text-rv-ink"}`}>{badge[x.id]}</span>}
                </a>
              </li>
            );
          })}
        </ul>
      </nav>

      <div className="min-w-0" data-testid={`section-${section}`}>
        {section !== "forms" && <SectionHeader title={t(lang, current.label)} help={t(lang, current.help)} />}
        {section === "interviews" && (
          <div className="jw-card p-5">
            <div className="mb-3 grid grid-cols-3 gap-1 rounded-2xl border-[1.5px] border-line p-1" role="tablist" data-testid="record-views">
              {(["review", "all", "drafts"] as View[]).map((v) => (
                <button key={v} role="tab" aria-selected={view === v} onClick={() => setView(v)} data-testid={`view-${v}`}
                  className={`min-h-11 rounded-xl px-2 text-sm font-semibold ${view === v ? "bg-primary text-on-primary" : "text-ink hover:bg-bg"}`}>
                  {t(lang, v === "review" ? "tabReview" : v === "all" ? "tabAll" : "tabDrafts")}
                </button>
              ))}
            </div>
            {rows.length === 0 ? <p className="text-muted">{t(lang, "noRecords")}</p> : (
              <ul className="flex flex-col gap-2">
                {rows.map((r) => (
                  <li key={r.id} className="rounded-2xl border-[1.5px] border-line bg-surface p-3" data-testid="record-row">
                    <div className="flex items-center justify-between gap-3">
                      <div className="min-w-0">
                        <div className="font-semibold">{r.name || "—"} <span className="text-xs font-normal text-muted">#{r.id.slice(0, 8)}</span></div>
                        <div className="text-xs text-muted">
                          {t(lang, "byAsha", { name: r.asha })} · {new Date(r.created_at).toLocaleString()} · {known("rs_", r.status)}{r.score != null && <> · {t(lang, "scoreN", { n: r.score })}</>}
                        </div>
                      </div>
                      <div className="flex shrink-0 flex-wrap justify-end gap-2">
                        {!!r.to_review && (
                          <button onClick={() => setOpen(r)} data-testid="open-review-record" className="jw-btn jw-primary min-h-11 text-sm">{t(lang, "reviewBtn")}</button>
                        )}
                        <a className={`jw-btn min-h-11 text-sm ${r.to_review ? "jw-ghost" : "jw-primary"}`} href={pdfUrl(r.id, Date.now(), lang)}
                          target="_blank" rel="noreferrer">{t(lang, "open")}</a>
                        <details className="relative" data-testid="record-more">
                          <summary className="jw-btn jw-ghost flex min-h-11 min-w-11 cursor-pointer list-none items-center justify-center px-2 [&::-webkit-details-marker]:hidden"
                            aria-label={`${t(lang, "moreActions")}: ${r.name || "#" + r.id.slice(0, 8)}`}>
                            <Icon name="more" />
                          </summary>
                          <div className="absolute right-0 z-10 mt-1 min-w-40 rounded-xl border-[1.5px] border-line bg-surface p-1 shadow-lg">
                            <button onClick={(e) => { (e.currentTarget.closest("details") as HTMLDetailsElement).open = false; setRemoveError(null); setRemoving(r); }}
                              data-testid="remove-record" aria-label={`${t(lang, "remove")} ${r.name || "#" + r.id.slice(0, 8)}`}
                              className="flex min-h-11 w-full items-center rounded-lg px-3 text-left text-sm font-semibold text-bad-ink hover:bg-bad">{t(lang, "remove")}</button>
                          </div>
                        </details>
                      </div>
                    </div>
                    <div className="mt-2 flex flex-wrap gap-1">
                      {!!r.to_review && <span className="jw-tag bg-rv text-rv-ink" data-testid="to-review">{t(lang, "toReview", { n: r.to_review })}</span>}
                      {r.flags.map((f) => <span key={f} className="jw-tag bg-line text-ink">{known("fl_", f)}</span>)}
                    </div>
                  </li>
                ))}
              </ul>
            )}
            {more && (
              <button onClick={loadMore} data-testid="load-more" className="jw-btn jw-ghost mt-3 min-h-11 w-full text-sm">{t(lang, "loadMore")}</button>
            )}
          </div>
        )}
        {section === "forms" && <FormLibrary lang={lang} onDrafts={setDrafts} />}
        {section === "export" && <ExportPanel lang={lang} />}
        {section === "team" && (
          <div className="grid items-start gap-5 xl:grid-cols-2">
            <AshaEmails lang={lang} />
            <SpeechStatus lang={lang} />
          </div>
        )}
        {section === "activity" && <LoginActivity lang={lang} />}
      </div>
      {removing && (
        <Panel label={t(lang, "removeTitle")} onClose={() => setRemoving(null)} width="max-w-md" testId="remove-dialog">
          <div className="flex flex-col gap-4 p-6">
            <h2 className="jw-serif text-2xl font-medium">{t(lang, "removeTitle")}</h2>
            <p className="text-ink">{t(lang, "removeBody", { name: removing.name ? ` (${removing.name})` : ` (#${removing.id.slice(0, 8)})` })}</p>
            {removeError && <p className="rounded-xl bg-bad px-3 py-2 text-sm text-bad-ink" role="alert">{removeError}</p>}
            <div className="grid gap-2 sm:grid-cols-2">
              <button onClick={() => setRemoving(null)} data-autofocus data-testid="cancel-remove" className="jw-btn jw-ghost min-h-12">{t(lang, "cancel")}</button>
              <button disabled={busy} onClick={() => void confirmRemove()} data-testid="confirm-remove"
                className="jw-btn min-h-12 bg-bad-ink text-white hover:opacity-90">{t(lang, "removeConfirm")}</button>
            </div>
          </div>
        </Panel>
      )}
      {open && (
        <SupervisorReview recordId={open.id} title={open.name || `#${open.id.slice(0, 8)}`} lang={lang}
          onClose={() => { setOpen(null); load(); }} onChanged={load} />
      )}
    </section>
  );
}
