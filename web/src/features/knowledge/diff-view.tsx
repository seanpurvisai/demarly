"use client";
// Current versus proposed markdown: a line diff, side by side or as one column.
import { useMemo, useState } from "react";

import { cn } from "@/lib/utils";

import { diffLines, diffStats, foldUnchanged, toSideBySide, type DiffLine } from "./diff";

const MARK = { add: "+", del: "−", same: "" } as const;
const SR = { add: "Added: ", del: "Removed: ", same: "" } as const;

function lineClass(kind: DiffLine["kind"]): string {
  return kind === "add" ? "bg-selected" : kind === "del" ? "bg-surface-muted text-danger" : "";
}

function LineText({ line }: { line?: DiffLine }) {
  if (!line) return <span className="block min-h-5" />;
  return (
    <span className={cn("flex min-h-5 gap-2 px-2", lineClass(line.kind))}>
      <span className="w-8 shrink-0 text-right text-muted-foreground tabular select-none" aria-hidden="true">
        {line.kind === "add" ? line.newNo : (line.oldNo ?? line.newNo)}
      </span>
      <span className="w-3 shrink-0 font-semibold select-none" aria-hidden="true">
        {MARK[line.kind]}
      </span>
      <span className="min-w-0 flex-1 break-words whitespace-pre-wrap">
        <span className="sr-only">{SR[line.kind]}</span>
        {line.text || " "}
      </span>
    </span>
  );
}

export function DiffView({ current, proposed, currentLabel = "Current", proposedLabel = "Proposed" }: { current: string; proposed: string; currentLabel?: string; proposedLabel?: string }) {
  const [view, setView] = useState<"side" | "lines">("side");
  const lines = useMemo(() => diffLines(current, proposed), [current, proposed]);
  const stats = useMemo(() => diffStats(lines), [lines]);
  const items = useMemo(() => foldUnchanged(lines, 3), [lines]);
  const rows = useMemo(() => {
    // Side by side: fold the same way, then pair the changed runs.
    const out: ({ gap: number } | { left?: DiffLine; right?: DiffLine })[] = [];
    let run: DiffLine[] = [];
    const flush = () => {
      if (run.length) out.push(...toSideBySide(run));
      run = [];
    };
    for (const it of items) {
      if (it.type === "gap") {
        flush();
        out.push({ gap: it.hidden });
      } else run.push(it.line);
    }
    flush();
    return out;
  }, [items]);

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-small text-muted-foreground tabular" role="status">
          {stats.added === 0 && stats.removed === 0 ? "No difference in the text." : `${stats.added} added, ${stats.removed} removed`}
        </p>
        <div role="group" aria-label="Diff layout" className="inline-flex rounded-sm border border-rule-strong">
          {(
            [
              ["side", "Side by side"],
              ["lines", "Line diff"],
            ] as const
          ).map(([v, label]) => (
            <button
              key={v}
              type="button"
              aria-pressed={view === v}
              onClick={() => setView(v)}
              className={cn("h-8 px-3 text-small font-semibold first:rounded-l-sm last:rounded-r-sm", view === v ? "bg-selected text-accent" : "hover:bg-hover")}
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      <div className="overflow-x-auto rounded-sm border border-rule font-mono text-small leading-5">
        {view === "side" ? (
          <div className="min-w-[40rem]">
            <div className="grid grid-cols-2 border-b border-rule bg-surface-muted font-sans text-caption font-semibold text-muted-foreground">
              <span className="px-2 py-1.5">{currentLabel}</span>
              <span className="border-l border-rule px-2 py-1.5">{proposedLabel}</span>
            </div>
            {rows.map((r, i) =>
              "gap" in r ? (
                <div key={i} className="border-y border-rule bg-surface-muted px-2 py-0.5 font-sans text-caption text-muted-foreground tabular">
                  {r.gap} unchanged {r.gap === 1 ? "line" : "lines"}
                </div>
              ) : (
                <div key={i} className="grid grid-cols-2">
                  <LineText line={r.left?.kind === "add" ? undefined : r.left} />
                  <div className="border-l border-rule">
                    <LineText line={r.right?.kind === "del" ? undefined : r.right} />
                  </div>
                </div>
              ),
            )}
          </div>
        ) : (
          <div>
            {items.map((it, i) =>
              it.type === "gap" ? (
                <div key={i} className="border-y border-rule bg-surface-muted px-2 py-0.5 font-sans text-caption text-muted-foreground tabular">
                  {it.hidden} unchanged {it.hidden === 1 ? "line" : "lines"}
                </div>
              ) : (
                <LineText key={i} line={it.line} />
              ),
            )}
          </div>
        )}
      </div>
    </div>
  );
}
