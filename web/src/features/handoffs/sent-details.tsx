"use client";
// The receipts: what was sent to the agent. Brief, citations and any packed context.
import { CitationTag } from "@/features/knowledge/citation-tag";

import type { Handoff } from "./types";

function show(value: unknown): string {
  if (typeof value === "string") return value;
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}

export function SentDetails({ handoff }: { handoff: Pick<Handoff, "brief" | "citations" | "context"> }) {
  // Empty values ({} or []) carry nothing worth showing.
  const empty = (v: unknown) => v == null || v === "" || (Array.isArray(v) ? v.length === 0 : typeof v === "object" && Object.keys(v as object).length === 0);
  const context = Object.entries(handoff.context ?? {}).filter(([k, v]) => k !== "citations" && !empty(v));
  return (
    <div className="flex flex-col gap-4">
      <section aria-label="Brief">
        <h4 className="mb-1 text-caption font-semibold text-muted-foreground">Brief</h4>
        {handoff.brief ? (
          <p className="max-w-[46rem] text-small break-words whitespace-pre-wrap">{handoff.brief}</p>
        ) : (
          <p className="text-small text-muted-foreground">No brief was sent beyond the title.</p>
        )}
      </section>
      {context.length ? (
        <section aria-label="Context">
          <h4 className="mb-1 text-caption font-semibold text-muted-foreground">Context sent</h4>
          <dl className="flex max-w-[46rem] flex-col border-t border-rule">
            {context.map(([key, value]) => (
              <div key={key} className="grid gap-x-4 gap-y-1 border-b border-rule py-2 sm:grid-cols-[10rem_1fr]">
                <dt className="text-small font-semibold">{key.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase())}</dt>
                <dd className="min-w-0 text-small break-words whitespace-pre-wrap">{show(value)}</dd>
              </div>
            ))}
          </dl>
        </section>
      ) : null}
      <section aria-label="Citations">
        <h4 className="mb-1 text-caption font-semibold text-muted-foreground">Knowledge cited</h4>
        {handoff.citations.length ? (
          <ul className="flex flex-wrap gap-x-4 gap-y-1">
            {handoff.citations.map((c) => (
              <li key={c}>
                <CitationTag id={c} />
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-small text-muted-foreground">No knowledge was attached. The agent can search for itself.</p>
        )}
      </section>
    </div>
  );
}
