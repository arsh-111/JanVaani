import { useEffect, useRef, type ReactNode } from "react";
import { Icon } from "./icons";

const stack: object[] = []; // open panels, topmost last: only the top one handles keys
const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), iframe, [tabindex]:not([tabindex="-1"])';

/** Modal surface: a centred dialog, or a drawer (right side; a bottom sheet under 600px).
 *  Traps focus, restores it on close, and closes on Escape / backdrop click when `onClose` is given. */
export function Panel({ label, onClose, variant = "center", width = "max-w-md", z = "z-50", testId, children }: {
  label: string; onClose?: () => void; variant?: "center" | "drawer"; width?: string; z?: string; testId?: string; children: ReactNode;
}) {
  const box = useRef<HTMLDivElement>(null);
  const close = useRef(onClose);
  close.current = onClose;

  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    const el = box.current;
    const first = el?.querySelector<HTMLElement>("[data-autofocus]") ?? el?.querySelector<HTMLElement>(FOCUSABLE);
    (first ?? el)?.focus();
    const me = {};
    stack.push(me);
    const onKey = (e: KeyboardEvent) => {
      if (stack[stack.length - 1] !== me) return;
      if (e.key === "Escape" && close.current) { e.preventDefault(); close.current(); return; }
      if (e.key !== "Tab" || !el) return;
      if (!el.contains(document.activeElement)) { e.preventDefault(); ((el.querySelector<HTMLElement>(FOCUSABLE)) ?? el).focus(); return; }
      const items = Array.from(el.querySelectorAll<HTMLElement>(FOCUSABLE));
      if (!items.length) { e.preventDefault(); return; }
      const a = items[0], b = items[items.length - 1];
      if (e.shiftKey && document.activeElement === a) { e.preventDefault(); b.focus(); }
      else if (!e.shiftKey && document.activeElement === b) { e.preventDefault(); a.focus(); }
    };
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      stack.splice(stack.indexOf(me), 1);
      before?.focus?.();
    };
  }, []);

  const drawer = variant === "drawer";
  return (
    <div className={`fixed inset-0 ${z} flex ${drawer ? "items-end justify-center sm:items-stretch sm:justify-end" : "items-center justify-center p-4"}`}>
      <div className="absolute inset-0 bg-scrim" onClick={() => close.current?.()} aria-hidden="true" data-testid={testId ? `${testId}-backdrop` : undefined} />
      <div ref={box} role="dialog" aria-modal="true" aria-label={label} tabIndex={-1} data-testid={testId}
        className={drawer
          ? `jw-panel-drawer jw-safe-bottom relative flex max-h-[90dvh] w-full flex-col overflow-hidden rounded-t-3xl bg-surface shadow-2xl sm:h-full sm:max-h-none sm:rounded-none sm:rounded-l-3xl ${width}`
          : `jw-panel-center relative flex max-h-[92vh] w-full flex-col overflow-hidden rounded-3xl bg-surface shadow-2xl ${width}`}>
        {drawer && <i className="mx-auto mt-2.5 block h-1.5 w-11 shrink-0 rounded-full bg-line sm:hidden" aria-hidden="true" />}
        {children}
      </div>
    </div>
  );
}

/** Standard panel header: serif title + close button. */
export function PanelHeader({ title, onClose, closeLabel, extra, className = "" }: { title: string; onClose?: () => void; closeLabel: string; extra?: ReactNode; className?: string }) {
  return (
    <div className={`flex items-center gap-2 border-b-[1.5px] border-line px-5 py-3 ${className}`}>
      <h2 className="jw-serif flex-1 text-[22px] font-medium leading-tight">{title}</h2>
      {extra}
      {onClose && (
        <button type="button" onClick={onClose} aria-label={closeLabel}
          className="flex h-11 w-11 items-center justify-center rounded-full text-muted hover:bg-bg"><Icon name="close" /></button>
      )}
    </div>
  );
}
