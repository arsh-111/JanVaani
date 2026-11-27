import { useId, useState, type ReactNode } from "react";

/** A section that is closed by default and opens when its header is tapped. Content is not rendered while closed. */
export function Collapsible({ title, badge, actions, testId, defaultOpen = false, children }: {
  title: string; badge?: ReactNode; actions?: ReactNode; testId?: string; defaultOpen?: boolean; children: ReactNode;
}) {
  const [open, setOpen] = useState(defaultOpen);
  const id = useId();
  return (
    <section data-testid={testId} className="rounded-xl border border-slate-200 bg-white">
      <div className="flex items-center justify-between gap-2 pr-2">
        <button type="button" onClick={() => setOpen(!open)} aria-expanded={open} aria-controls={id}
          data-testid={testId ? `${testId}-toggle` : undefined}
          className="flex min-h-12 flex-1 items-center gap-2 px-3 text-left text-sm font-semibold text-slate-700">
          <span aria-hidden className={`inline-block transition-transform ${open ? "rotate-90" : ""}`}>▸</span>
          {title}
          {badge != null && <span className="rounded-full bg-slate-100 px-2 text-xs font-medium text-slate-600">{badge}</span>}
        </button>
        {open && actions}
      </div>
      {open && <div id={id} className="px-2 pb-2">{children}</div>}
    </section>
  );
}
