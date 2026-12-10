import { useCallback, useEffect, useRef, useState, type PointerEvent as RPointerEvent } from "react";
import { api, ApiError, auth } from "../lib/api";
import { t, type Key, type Lang } from "../lib/i18n";
import type { FormInfo, Question } from "./FormLibrary";

export type Rect = [number, number, number, number];
export interface PageInfo { index: number; width: number; height: number; text_layer: boolean }
export interface Box {
  field_id: string; page: number; kind: string; movable: boolean; label: string; added: boolean;
  rect: Rect; label_rect?: Rect | null; options?: Record<string, Rect>;
}
export interface Missed { page: number; rect: Rect; text: string }
interface PagesView { pages: PageInfo[]; boxes: Box[]; missed: Missed[] }

const ZOOMS = [1, 1.5, 2, 3];
const FREE = ["text", "int", "number", "date", "phone", "pincode", "email", "identifier", "abha_number", "abha_address", "lgd_code", "hfr_id"];
const TYPES = [...FREE, "yesno", "choice", "multi"];
const LANG_KEY: Record<Lang, Key> = { en: "langEn", mr: "langMr", hi: "langHi" };
const MIN = 3; // points
const YES_NO: Record<Lang, [string, string]> = { en: ["Yes", "No"], mr: ["होय", "नाही"], hi: ["हाँ", "नहीं"] };

/** What is being edited: a new question ("add") or the place of an existing one ("fix"). Rects are PDF points. */
interface Edit {
  mode: "add" | "fix"; fieldId?: string; page: number;
  label?: Rect; answer?: Rect; options: (Rect | null)[];
  text: string; inLang: Lang; type: string; yesnoCircle: boolean; optTexts: string[]; reading: boolean;
}
type Target = "label" | "answer" | number; // which rect of the edit; a number = option index
type Drag = { kind: "draw" | "move" | "resize"; target: Target; start: [number, number]; orig: Rect; corner?: number };

const norm = (a: [number, number], b: [number, number]): Rect =>
  [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[0], b[0]), Math.max(a[1], b[1])];
const r2 = (r: Rect): Rect => r.map((x) => Math.round(x * 100) / 100) as Rect;

/**
 * Supervisor: the blank form, page by page, with every answer place the reader found (blue), printed text no
 * question covers (amber: possibly missed) and fixed places (grey). Draw boxes to mark a missed question (question
 * box -> answer type -> answer box or one box per printed option), or move / resize a found box. Everything is
 * saved as an ordinary place on the PDF, so the question is filled in place.
 */
export function PdfMarker({ base, lang, source, questions, onDraft }: {
  base: string; lang: Lang; source: Lang; questions: Question[]; onDraft: (d: FormInfo) => void;
}) {
  const [view, setView] = useState<PagesView | null>(null);
  const [page, setPage] = useState(0);
  const [zoom, setZoom] = useState(1);
  const [edit, setEdit] = useState<Edit | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [pxPerPt, setPxPerPt] = useState(1);
  const svg = useRef<SVGSVGElement>(null);
  const drag = useRef<Drag | null>(null);

  const load = useCallback(() => api<PagesView>(`${base}/pages`).then((v) => {
    setView(v);
    setPage((p) => (v.pages.some((x) => x.index === p) ? p : (v.boxes[0]?.page ?? 0)));
  }).catch((e) => setError(e instanceof ApiError ? e.message : String(e))), [base]);
  useEffect(() => { void load(); }, [load]);

  const info = view?.pages.find((p) => p.index === page);
  useEffect(() => { // handles stay finger-sized whatever the zoom: size them in screen pixels
    const el = svg.current;
    if (!el || !info) return;
    const update = () => setPxPerPt(el.getBoundingClientRect().width / info.width || 1);
    update();
    const ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(update) : null;
    ro?.observe(el);
    return () => ro?.disconnect();
  }, [info, zoom]);

  if (!view) return <p className="mt-3 text-sm text-muted" role="status">{error ?? "…"}</p>;
  if (!info) return null;
  const dpi = Math.min(200, Math.round(110 * zoom));
  const src = `${base}/pages/${page}.png?dpi=${dpi}&token=${encodeURIComponent(auth.token || "")}`;
  const boxes = view.boxes.filter((b) => b.page === page);
  const missed = view.missed.filter((m) => m.page === page);
  const hs = 12 / pxPerPt; // handle size in points
  const q = (id?: string) => questions.find((x) => x.id === id);
  const choiceLike = (e: Edit) => e.type === "choice" || e.type === "multi" || (e.type === "yesno" && e.yesnoCircle);

  // ------------------------------------------------------------------ edit state
  const run = async <T,>(fn: () => Promise<T>, then: (r: T) => void) => {
    setBusy(true); setError(null);
    try { then(await fn()); } catch (e) { setError(e instanceof ApiError ? e.message : String(e)); } finally { setBusy(false); }
  };
  const read = (r: Rect, apply: (text: string) => void) => {
    setEdit((e) => (e ? { ...e, reading: true } : e));
    api<{ text: string }>(`${base}/pages/${page}/read`, { method: "POST", json: { rect: r2(r) } })
      .then((x) => apply(x.text)).catch(() => undefined)
      .finally(() => setEdit((e) => (e ? { ...e, reading: false } : e)));
  };
  const startAdd = () => setEdit({ mode: "add", page, options: [], text: "", inLang: source, type: "text", yesnoCircle: false, optTexts: [], reading: false });
  const startFix = (b: Box) => {
    if (!b.movable) { setError(t(lang, "notMovable")); return; }
    const qq = q(b.field_id);
    const opts = b.kind === "circle" ? (qq?.options ?? []).map((o) => (o.value && b.options?.[o.value]) || null) : [];
    setError(null);
    setEdit({ mode: "fix", fieldId: b.field_id, page, answer: b.kind === "circle" ? undefined : b.rect, options: opts,
      text: b.label, inLang: source, type: b.kind === "circle" ? "choice" : qq?.type ?? "text", yesnoCircle: b.kind === "circle",
      optTexts: (qq?.options ?? []).map((o) => o.labels?.[lang] ?? o.label), reading: false });
  };
  const setRect = (e: Edit, target: Target, r: Rect): Edit => {
    if (target === "label") return { ...e, label: r };
    if (target === "answer") return { ...e, answer: r };
    const options = [...e.options];
    options[target] = r;
    return { ...e, options };
  };
  const rectOf = (e: Edit, target: Target) => (target === "label" ? e.label : target === "answer" ? e.answer : e.options[target]) ?? undefined;
  // what a new drag on empty paper draws, at this point of the workflow
  const drawTarget = (e: Edit): Target | null => {
    if (e.mode === "fix") return e.yesnoCircle ? null : "answer";
    if (!e.label) return "label";
    if (e.type === "yesno" && e.yesnoCircle) return e.options.length < 2 ? e.options.length : null; // Yes, then No
    return choiceLike(e) ? e.options.length : "answer";
  };

  // ------------------------------------------------------------------ pointer handling (mouse, pen and touch)
  const pt = (ev: RPointerEvent): [number, number] => {
    const r = svg.current!.getBoundingClientRect();
    return [Math.max(0, Math.min(info.width, ((ev.clientX - r.left) / r.width) * info.width)),
      Math.max(0, Math.min(info.height, ((ev.clientY - r.top) / r.height) * info.height))];
  };
  const begin = (ev: RPointerEvent, d: Drag) => {
    ev.stopPropagation();
    (ev.target as Element).setPointerCapture?.(ev.pointerId);
    drag.current = d;
  };
  const onPaperDown = (ev: RPointerEvent) => {
    if (!edit || edit.page !== page) return;
    const target = drawTarget(edit);
    if (target === null) return;
    const p = pt(ev);
    begin(ev, { kind: "draw", target, start: p, orig: [p[0], p[1], p[0], p[1]] });
    setEdit(setRect(edit, target, [p[0], p[1], p[0], p[1]]));
  };
  const onMove = (ev: RPointerEvent) => {
    const d = drag.current;
    if (!d || !edit) return;
    const p = pt(ev);
    const [dx, dy] = [p[0] - d.start[0], p[1] - d.start[1]];
    let r: Rect;
    if (d.kind === "draw") r = norm(d.start, p);
    else if (d.kind === "move") {
      const [w, h] = [d.orig[2] - d.orig[0], d.orig[3] - d.orig[1]];
      const x0 = Math.max(0, Math.min(info.width - w, d.orig[0] + dx)), y0 = Math.max(0, Math.min(info.height - h, d.orig[1] + dy));
      r = [x0, y0, x0 + w, y0 + h];
    } else { // resize: the dragged corner follows the pointer, the opposite one stays
      const c = d.corner!;
      const fixed: [number, number] = [c % 2 === 0 ? d.orig[2] : d.orig[0], c < 2 ? d.orig[3] : d.orig[1]];
      r = norm(fixed, p);
    }
    setEdit(setRect(edit, d.target, r));
  };
  const onUp = () => {
    const d = drag.current;
    drag.current = null;
    if (!d || !edit) return;
    const r = rectOf(edit, d.target);
    if (!r) return;
    if (r[2] - r[0] < MIN || r[3] - r[1] < MIN) { // a tap, not a box: undo
      if (d.kind === "draw") setEdit(d.target === "label" ? { ...edit, label: undefined } : d.target === "answer" ? { ...edit, answer: undefined }
        : { ...edit, options: edit.options.slice(0, d.target as number), optTexts: edit.optTexts.slice(0, d.target as number) });
      return;
    }
    if (edit.mode === "add" && d.kind === "draw" && d.target === "label") read(r, (text) => setEdit((e) => (e && !e.text ? { ...e, text } : e)));
    if (edit.mode === "add" && d.kind === "draw" && typeof d.target === "number" && edit.type !== "yesno") {
      const i = d.target;
      read(r, (text) => setEdit((e) => {
        if (!e) return e;
        const optTexts = [...e.optTexts];
        optTexts[i] = optTexts[i] || text;
        return { ...e, optTexts };
      }));
    }
  };
  const pickMissed = (m: Missed) => {
    if (!edit || edit.mode !== "add" || edit.label) return;
    setEdit({ ...edit, label: m.rect, text: m.text });
  };

  // ------------------------------------------------------------------ save
  const ready = edit && (edit.mode === "fix"
    ? (choiceLike(edit) ? edit.options.some(Boolean) : !!edit.answer)
    : edit.text.trim() && edit.label && (edit.type === "yesno" && edit.yesnoCircle ? edit.options.length === 2 : choiceLike(edit)
      ? edit.options.length >= 2 && edit.optTexts.slice(0, edit.options.length).every((x) => x?.trim())
      : !!edit.answer));
  const save = () => {
    if (!edit || !ready) return;
    const place: Record<string, unknown> = { page: edit.page };
    if (edit.label) place.label_rect = r2(edit.label);
    if (choiceLike(edit)) place.option_rects = edit.options.map((r) => (r ? r2(r) : null));
    else place.rect = r2(edit.answer!);
    if (edit.mode === "fix") {
      void run(() => api<FormInfo>(`${base}/fields/${encodeURIComponent(edit.fieldId!)}/place`, { method: "PUT", json: place }),
        (d) => { onDraft(d); setEdit(null); void load(); });
      return;
    }
    const spec: Record<string, unknown> = { label: { [edit.inLang]: edit.text.trim() }, type: edit.type, place };
    if (edit.type === "choice" || edit.type === "multi") {
      spec.options = edit.optTexts.slice(0, edit.options.length).map((x) => ({ label: { [edit.inLang]: x.trim() } }));
    }
    void run(() => api<FormInfo>(`${base}/fields`, { method: "POST", json: spec }), (d) => { onDraft(d); setEdit(null); void load(); });
  };

  // ------------------------------------------------------------------ drawing
  const editRects: { target: Target; r: Rect; tag: string }[] = edit && edit.page === page ? [
    ...(edit.label ? [{ target: "label" as Target, r: edit.label, tag: "Q" }] : []),
    ...(edit.answer ? [{ target: "answer" as Target, r: edit.answer, tag: "A" }] : []),
    ...edit.options.flatMap((r, i) => (r ? [{ target: i as Target, r, tag: String(i + 1) }] : [])),
  ] : [];
  const stageText = !edit ? null : edit.mode === "fix" ? t(lang, "fixHelp")
    : !edit.label ? t(lang, "stageLabel") : choiceLike(edit) ? t(lang, "stageOptions") : t(lang, "stageAnswer");

  return (
    <div className="mt-3 grid gap-3" data-testid="pdf-marker">
      <p className="text-xs text-muted">{t(lang, "markHelp")}</p>
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <button className="jw-btn jw-ghost min-h-11 px-3" disabled={page <= 0 || !!edit} onClick={() => setPage(page - 1)} aria-label="‹">‹</button>
        <span data-testid="marker-page">{t(lang, "pageOf", { n: page + 1, total: view.pages.length })}</span>
        <button className="jw-btn jw-ghost min-h-11 px-3" disabled={page >= view.pages.length - 1 || !!edit} onClick={() => setPage(page + 1)} aria-label="›">›</button>
        <span className="flex-1" />
        <button className="jw-btn jw-ghost min-h-11 px-3" disabled={zoom === ZOOMS[0]} aria-label={t(lang, "zoomOut")} title={t(lang, "zoomOut")}
          onClick={() => setZoom(ZOOMS[Math.max(0, ZOOMS.indexOf(zoom) - 1)])}>−</button>
        <span className="w-12 text-center text-xs text-muted">{Math.round(zoom * 100)}%</span>
        <button className="jw-btn jw-ghost min-h-11 px-3" disabled={zoom === ZOOMS[ZOOMS.length - 1]} aria-label={t(lang, "zoomIn")} title={t(lang, "zoomIn")}
          onClick={() => setZoom(ZOOMS[Math.min(ZOOMS.length - 1, ZOOMS.indexOf(zoom) + 1)])}>+</button>
      </div>
      <div className="flex flex-wrap gap-3 text-xs text-muted" aria-hidden="true">
        <span><i className="mr-1 inline-block h-3 w-3 rounded-sm border-2 border-primary align-middle" />{t(lang, "legendFound")}</span>
        <span><i className="mr-1 inline-block h-3 w-3 rounded-sm align-middle" style={{ background: "rgb(245 158 11 / .35)", border: "1.5px dashed rgb(180 83 9)" }} />{t(lang, "legendMissed")}</span>
        <span><i className="mr-1 inline-block h-3 w-3 rounded-sm border-2 border-dashed border-line align-middle" />{t(lang, "legendFixed")}</span>
      </div>
      {!info.text_layer && <p className="rounded-xl bg-rv px-3 py-2 text-xs text-rv-ink">{t(lang, "noTextLayer")}</p>}
      {error && <p role="alert" className="rounded-xl bg-bad px-3 py-2 text-sm text-bad-ink">{error}</p>}

      <div className="max-h-[75vh] overflow-auto rounded-xl border-[1.5px] border-line bg-bg">
        <div className="relative" style={{ width: `${zoom * 100}%` }}>
          <img src={src} alt={t(lang, "pageOf", { n: page + 1, total: view.pages.length })} className="block w-full select-none" draggable={false} />
          <svg ref={svg} viewBox={`0 0 ${info.width} ${info.height}`} className="absolute inset-0 h-full w-full" data-testid="marker-svg"
            style={{ touchAction: edit ? "none" : "auto", cursor: edit && drawTarget(edit) !== null ? "crosshair" : "default" }}
            onPointerDown={onPaperDown} onPointerMove={onMove} onPointerUp={onUp} onPointerCancel={onUp}>
            {missed.map((m, i) => (
              <rect key={`m${i}`} x={m.rect[0]} y={m.rect[1]} width={m.rect[2] - m.rect[0]} height={m.rect[3] - m.rect[1]}
                fill="rgb(245 158 11 / .28)" stroke="rgb(180 83 9)" strokeDasharray="3 2" strokeWidth={1 / pxPerPt}
                data-testid="missed-region" style={{ cursor: edit?.mode === "add" && !edit.label ? "pointer" : undefined }}
                onPointerDown={(ev) => { if (edit?.mode === "add" && !edit.label) { ev.stopPropagation(); pickMissed(m); } }}>
                <title>{m.text}</title>
              </rect>
            ))}
            {boxes.filter((b) => b.field_id !== edit?.fieldId).map((b) => {
              const rects = b.kind === "circle" && b.options ? Object.values(b.options) : [b.rect];
              return (
                <g key={b.field_id} data-testid="found-box" data-field={b.field_id} style={{ cursor: !edit && b.movable ? "pointer" : undefined }}
                  onPointerDown={(ev) => { if (!edit) { ev.stopPropagation(); startFix(b); } }}>
                  <title>{b.label}</title>
                  {rects.map((r, i) => (
                    <rect key={i} x={r[0]} y={r[1]} width={r[2] - r[0]} height={r[3] - r[1]} fill="transparent"
                      stroke={b.movable ? "var(--primary)" : "var(--muted)"} strokeWidth={1.5 / pxPerPt} strokeDasharray={b.movable ? undefined : "4 3"} />
                  ))}
                  {b.label_rect && <rect x={b.label_rect[0]} y={b.label_rect[1]} width={b.label_rect[2] - b.label_rect[0]} height={b.label_rect[3] - b.label_rect[1]}
                    fill="transparent" stroke="var(--primary)" strokeWidth={1 / pxPerPt} strokeDasharray="2 2" />}
                </g>
              );
            })}
            {editRects.map(({ target, r, tag }) => (
              <g key={String(target)} data-testid={`edit-rect-${target}`}>
                <rect x={r[0]} y={r[1]} width={r[2] - r[0]} height={r[3] - r[1]} fill="rgb(28 118 192 / .12)" stroke="var(--primary)"
                  strokeWidth={2.5 / pxPerPt} style={{ cursor: "move" }} onPointerDown={(ev) => begin(ev, { kind: "move", target, start: pt(ev), orig: r })} />
                <text x={r[0] + 2 / pxPerPt} y={r[1] - 3 / pxPerPt} fontSize={11 / pxPerPt} fill="var(--primary-dark)" fontWeight="700">{tag}</text>
                {[[r[0], r[1]], [r[2], r[1]], [r[0], r[3]], [r[2], r[3]]].map(([x, y], c) => (
                  <rect key={c} x={x - hs / 2} y={y - hs / 2} width={hs} height={hs} fill="var(--surface)" stroke="var(--primary)" strokeWidth={1.5 / pxPerPt}
                    style={{ cursor: c === 0 || c === 3 ? "nwse-resize" : "nesw-resize" }} data-testid="resize-handle"
                    onPointerDown={(ev) => begin(ev, { kind: "resize", target, start: pt(ev), orig: r, corner: c })} />
                ))}
              </g>
            ))}
          </svg>
        </div>
      </div>

      {!edit ? (
        <button type="button" className="jw-btn jw-primary min-h-12" onClick={startAdd} data-testid="mark-new">+ {t(lang, "markNew")}</button>
      ) : (
        <div className="grid gap-2 rounded-xl border-[1.5px] border-primary-soft bg-bg p-3 text-sm" data-testid="marker-panel">
          <p className="font-semibold" role="status" data-testid="marker-stage">{edit.reading ? t(lang, "readingBox") : stageText}</p>
          {edit.mode === "add" && (
            <>
              <div className="grid gap-2 sm:grid-cols-[1fr_9rem]">
                <label className="text-xs font-semibold">{t(lang, "newLabelIn")}
                  <input className="jw-input mt-1 min-h-11 text-sm" value={edit.text} lang={edit.inLang} data-testid="marker-label"
                    onChange={(e) => setEdit({ ...edit, text: e.target.value })} />
                </label>
                <label className="text-xs font-semibold">{t(lang, "writtenIn")}
                  <select className="jw-input mt-1 min-h-11 text-sm" value={edit.inLang} onChange={(e) => setEdit({ ...edit, inLang: e.target.value as Lang })}>
                    {(["en", "mr", "hi"] as Lang[]).map((l) => <option key={l} value={l}>{t(lang, LANG_KEY[l])}</option>)}
                  </select>
                </label>
              </div>
              <label className="text-xs font-semibold">{t(lang, "fType")}
                <select className="jw-input mt-1 min-h-11 text-sm" value={edit.type} data-testid="marker-type"
                  onChange={(e) => setEdit({ ...edit, type: e.target.value, answer: undefined, options: [], optTexts: [] })}>
                  {TYPES.map((x) => <option key={x} value={x}>{x}</option>)}
                </select>
              </label>
              {edit.type === "yesno" && (
                <fieldset className="flex flex-wrap items-center gap-3 text-xs font-semibold">
                  <legend className="mb-1">{t(lang, "yesnoHow")}</legend>
                  {[false, true].map((c) => (
                    <label key={String(c)} className="flex min-h-11 items-center gap-2 font-normal">
                      <input type="radio" name="yesno-how" className="h-5 w-5 accent-primary" checked={edit.yesnoCircle === c}
                        onChange={() => setEdit({ ...edit, yesnoCircle: c, answer: undefined, options: [], optTexts: c ? [...YES_NO[lang]] : [] })} />
                      {t(lang, c ? "yesnoCircle" : "yesnoWrite")}
                    </label>
                  ))}
                </fieldset>
              )}
              {choiceLike(edit) && edit.options.length > 0 && (
                <ol className="grid gap-1">
                  {edit.options.map((_, i) => (
                    <li key={i}>
                      <input className="jw-input min-h-11 text-sm" value={edit.optTexts[i] ?? ""} lang={edit.inLang} data-testid="marker-option"
                        aria-label={t(lang, "optionN", { n: i + 1 })} placeholder={t(lang, "optionN", { n: i + 1 })}
                        disabled={edit.type === "yesno"}
                        onChange={(e) => { const optTexts = [...edit.optTexts]; optTexts[i] = e.target.value; setEdit({ ...edit, optTexts }); }} />
                    </li>
                  ))}
                  <li><button type="button" className="jw-btn jw-ghost min-h-11 text-sm"
                    onClick={() => setEdit({ ...edit, options: edit.options.slice(0, -1), optTexts: edit.optTexts.slice(0, edit.options.length - 1) })}>
                    {t(lang, "removeLast")}</button></li>
                </ol>
              )}
            </>
          )}
          {edit.mode === "fix" && <p className="text-xs text-muted">{edit.text}</p>}
          <div className="flex flex-wrap gap-2">
            <button className="jw-btn jw-primary min-h-11 text-sm" disabled={busy || !ready} onClick={save} data-testid="marker-save">
              {t(lang, edit.mode === "fix" ? "savePlace" : "addIt")}
            </button>
            {edit.mode === "add" && edit.label && (
              <button className="jw-btn jw-ghost min-h-11 text-sm" onClick={() => setEdit({ ...edit, label: undefined, text: "" })}>{t(lang, "redraw")}</button>
            )}
            <button className="jw-btn jw-ghost min-h-11 text-sm" onClick={() => { setEdit(null); setError(null); }}>{t(lang, "cancel")}</button>
          </div>
        </div>
      )}
    </div>
  );
}
