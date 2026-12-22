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
    <dl className={cn("@container min-w-0 text-small", className)}>
      {entries.map((e) => {
        const expanded = !!open[e.key];
        return (
          <div key={e.key} className="grid min-w-0 gap-x-4 border-t border-rule py-2 [overflow-wrap:anywhere] @md:grid-cols-[minmax(7rem,11rem)_minmax(0,1fr)]">
            <dt className="text-caption font-semibold text-muted-foreground">{e.label}</dt>
            <dd className="min-w-0">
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
