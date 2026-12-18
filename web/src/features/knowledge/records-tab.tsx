"use client";
// The records an agent receives from this page: each paragraph with its citation id.
import { useEffect, useRef } from "react";

import { CopyButton } from "@/components/ui/copy-button";
import { SkeletonRows } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";

import { CitationTag } from "./citation-tag";
import { ErrorNotice } from "./error-notice";
import { useRecords } from "./hooks";

export function RecordsTab({ pageId, highlight }: { pageId: string; highlight: string | null }) {
  const { data, error, isLoading, mutate } = useRecords(pageId);
  const marked = useRef<HTMLLIElement | null>(null);

  useEffect(() => {
    if (data && highlight) marked.current?.scrollIntoView({ block: "center", behavior: "auto" });
  }, [data, highlight]);

  if (error && !data) return <ErrorNotice error={error} onRetry={() => void mutate()} />;
  if (isLoading && !data) return <SkeletonRows rows={4} />;
  if (!data || data.length === 0) {
    return (
      <p className="max-w-[40rem] text-small text-muted-foreground">
        This page has no records yet. Records are made from the paragraphs of a saved page, so an empty page has none.
      </p>
    );
  }

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="max-w-[40rem] text-small text-muted-foreground">
          This is what an agent receives: each paragraph with a citation id it can quote back.
        </p>
        <CopyButton value={JSON.stringify(data.map((r) => ({ citation_id: r.citation_id, heading: r.heading, text: r.text })), null, 2)} label="Copy as JSON" variant="secondary" />
      </div>
      <ol className="flex flex-col border-t border-rule">
        {data.map((r) => {
          const on = highlight === r.citation_id;
          return (
            <li
              key={r.id}
              ref={on ? marked : undefined}
              aria-current={on ? "true" : undefined}
              className={cn("scroll-mt-20 border-b border-rule px-3 py-3", on && "bg-surface selected-bar")}
            >
              <div className="mb-1 flex flex-wrap items-center gap-x-3 gap-y-0.5">
                <CitationTag id={r.citation_id} />
                {r.heading ? <span className="text-caption text-muted-foreground">{r.heading}</span> : null}
              </div>
              <p className="max-w-[44rem] text-body break-words whitespace-pre-line">{r.text}</p>
            </li>
          );
        })}
      </ol>
    </div>
  );
}
