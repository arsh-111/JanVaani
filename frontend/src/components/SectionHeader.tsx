import type { ReactNode } from "react";

/** Every section opens the same way: serif title, one line on what it is for, its main action on the right. */
export function SectionHeader({ title, help, action }: { title: string; help?: string; action?: ReactNode }) {
  return (
    <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
      <div className="min-w-0">
        <h2 className="jw-serif text-[26px] font-medium leading-tight">{title}</h2>
        {help && <p className="mt-1 max-w-prose text-sm text-muted">{help}</p>}
      </div>
      {action}
    </div>
  );
}
