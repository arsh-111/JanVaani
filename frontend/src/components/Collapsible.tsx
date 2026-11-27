import { useId, useState, type ReactNode } from "react";

/** A section that is closed by default and opens when its header is tapped. Content is not rendered while closed. */
export function Collapsible({ title, badge, actions, testId, defaultOpen = false, children }: {
  title: string; badge?: ReactNode; actions?: ReactNode; testId?: string; defaultOpen?: boolean; children: ReactNode;
}) {
  const [open, setOpen] = useState(defaultOpen);
  const id = useId();
  return (
    <section data-testid={testId} className="jw-card">
      <div className="flex items-center justify-between gap-2 pr-2">
        <button type="button" onClick={() => setOpen(!open)} aria-expanded={open} aria-controls={id}
          data-testid={testId ? `${testId}-toggle` : undefined}
          className="flex min-h-12 flex-1 items-center gap-2 rounded-[18px] px-4 text-left text-sm font-semibold text-ink">
          <span aria-hidden className={`inline-block transition-transform ${open ? "rotate-90" : ""}`}>▸</span>
          {title}
          {badge != null && <span className="jw-tag bg-line text-ink">{badge}</span>}
        </button>
        {open && actions}
      </div>
      {open && <div id={id} className="px-3 pb-3">{children}</div>}
    </section>
  );
}
