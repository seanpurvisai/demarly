"use client";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

import type { PreviewEntry } from "./logic";

/** Key/value rows. Long values are cut to a few lines with a Show all toggle. Text is never rendered as markup. */
export function KeyValueList({ entries, className }: { entries: PreviewEntry[]; className?: string }) {
  const [open, setOpen] = useState<Record<string, boolean>>({});
  if (entries.length === 0) return <p className={cn("text-small text-muted-foreground", className)}>No details were sent.</p>;
  return (
    <dl className={cn("grid grid-cols-1 gap-x-4 text-small sm:grid-cols-[minmax(7rem,11rem)_1fr]", className)}>
      {entries.map((e) => {
        const expanded = !!open[e.key];
        return (
          <div key={e.key} className="contents">
            <dt className="pt-2 text-caption font-semibold text-muted-foreground sm:border-t sm:border-rule sm:py-2">{e.label}</dt>
            <dd className="min-w-0 pb-2 sm:border-t sm:border-rule sm:py-2">
              <p className="break-words whitespace-pre-wrap">{expanded ? e.value : e.preview}</p>
              {e.collapsible ? (
                <Button
                  variant="link"
                  size="sm"
                  className="mt-1 h-auto text-caption"
                  aria-expanded={expanded}
                  onClick={() => setOpen((o) => ({ ...o, [e.key]: !expanded }))}
                >
                  {expanded ? "Show less" : "Show all"}
                </Button>
              ) : null}
            </dd>
          </div>
        );
      })}
    </dl>
  );
}
