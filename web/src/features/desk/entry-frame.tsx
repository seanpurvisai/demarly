import type { ReactNode } from "react";

import { formatDateTime, formatTime } from "@/lib/format";

/**
 * One transcript entry. Your own messages sit on the right in a soft card; everything else reads
 * left to right with a logo beside it (the Demarly mark for the orchestrator, the product logo for an
 * agent) and a small label line (who, time). System notes are a quiet centred line.
 */
export function EntryFrame({
  label,
  time,
  quiet = false,
  aside,
  kind,
  avatar,
  children,
}: {
  label: ReactNode;
  time: string;
  quiet?: boolean;
  aside?: ReactNode;
  kind: string;
  /** The logo in the left column. */
  avatar?: ReactNode;
  children: ReactNode;
}) {
  const stamp = (
    <time dateTime={time} title={formatDateTime(time)} className="tabular text-subtle-foreground">
      {formatTime(time)}
    </time>
  );

  if (kind === "user") {
    return (
      <article data-kind={kind} className="flex flex-col items-end py-3">
        <header className="mb-1.5 flex flex-wrap items-baseline justify-end gap-x-2 gap-y-0.5 pr-1 text-caption">
          {aside}
          <span className="font-medium text-muted-foreground">{label}</span>
          {stamp}
        </header>
        <div className="max-w-[min(38rem,88%)] rounded-xl rounded-tr-xs border border-rule bg-raised px-4 py-2.5 shadow-xs">{children}</div>
      </article>
    );
  }

  if (quiet) {
    return (
      <article data-kind={kind} className="flex flex-col items-center gap-1 py-3 text-center">
        <header className="flex items-baseline gap-2 text-caption">
          <span className="font-medium text-muted-foreground">{label}</span>
          {stamp}
        </header>
        <div className="max-w-[40rem]">{children}</div>
      </article>
    );
  }

  return (
    <article data-kind={kind} className="grid grid-cols-[2rem_minmax(0,1fr)] gap-x-3 py-3">
      <div className="pt-0.5">{avatar}</div>
      <div className="min-w-0">
        <header className="mb-1.5 flex min-h-5 flex-wrap items-center gap-x-2 gap-y-0.5 text-caption">
          <span className="font-semibold text-foreground">{label}</span>
          {stamp}
          {aside}
        </header>
        {children}
      </div>
    </article>
  );
}
