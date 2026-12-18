"use client";
// The event timeline of one handoff: state changes, text, tool calls and results as compact rows,
// questions and answers. Rows that carry a payload open with the native <details>.
import { ChevronRight } from "lucide-react";
import type { ReactNode } from "react";

import { StatusPill } from "@/components/ui/status-pill";
import { formatTime } from "@/lib/format";

import { RichText } from "./markdown";
import type { HandoffEvent } from "./types";

function text(data: Record<string, unknown>, key = "text"): string {
  const v = data[key];
  return typeof v === "string" ? v : v == null ? "" : JSON.stringify(v);
}

function pretty(value: unknown): string {
  if (typeof value === "string") return value;
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}

function Row({ event, label, children }: { event: HandoffEvent; label: ReactNode; children?: ReactNode }) {
  return (
    <li className="grid grid-cols-[3.25rem_1fr] gap-x-3 border-b border-rule py-2 sm:grid-cols-[3.25rem_7.5rem_1fr]">
      <time dateTime={event.created_at} className="tabular text-caption text-muted-foreground">
        {formatTime(event.created_at)}
      </time>
      <span className="text-caption font-semibold text-muted-foreground sm:text-small">{label}</span>
      <div className="col-span-2 min-w-0 text-small sm:col-span-1">{children}</div>
    </li>
  );
}

function Fold({ summary, children }: { summary: ReactNode; children: ReactNode }) {
  return (
    <details className="group">
      <summary className="flex cursor-pointer list-none items-center gap-1.5 text-small marker:hidden [&::-webkit-details-marker]:hidden">
        <ChevronRight className="size-3.5 shrink-0 transition-transform group-open:rotate-90" aria-hidden="true" />
        <span className="min-w-0 truncate">{summary}</span>
      </summary>
      <pre className="mt-2 max-h-80 overflow-auto rounded-sm border border-rule bg-surface-muted px-3 py-2 font-mono text-caption leading-relaxed break-words whitespace-pre-wrap">{children}</pre>
    </details>
  );
}

export function TimelineRow({ event }: { event: HandoffEvent }) {
  const d = event.data;
  switch (event.kind) {
    case "state": {
      const to = text(d, "state");
      const from = text(d, "from");
      return (
        <Row event={event} label="State">
          <span className="flex flex-wrap items-center gap-x-2">
            <StatusPill status={to} variant="plain" />
            {from ? <span className="text-caption text-muted-foreground">from {from.replace(/_/g, " ")}</span> : null}
            {d.reason ? <span className="text-muted-foreground">{text(d, "reason")}</span> : null}
          </span>
        </Row>
      );
    }
    case "assistant":
      return (
        <Row event={event} label={d.progress ? "Progress" : "Agent"}>
          <RichText source={text(d)} />
        </Row>
      );
    case "thinking":
      return (
        <Row event={event} label="Thinking">
          <Fold summary={<span className="text-muted-foreground">Reasoning (open to read)</span>}>{text(d)}</Fold>
        </Row>
      );
    case "tool_call":
      return (
        <Row event={event} label="Tool call">
          <Fold summary={<code className="font-mono text-caption">{text(d, "name") || "tool"}</code>}>{pretty(d.input)}</Fold>
        </Row>
      );
    case "tool_result":
      return (
        <Row event={event} label="Tool result">
          <Fold
            summary={
              <span>
                {d.is_error ? "Error" : "Returned"}
                <span className="text-muted-foreground"> · {text(d, "content").slice(0, 80) || "no content"}</span>
              </span>
            }
          >
            {pretty(d.content)}
          </Fold>
        </Row>
      );
    case "result":
      return (
        <Row event={event} label="Result">
          <RichText source={text(d, "summary") || text(d)} />
        </Row>
      );
    case "question":
      return (
        <Row event={event} label="Question">
          <p className="break-words whitespace-pre-wrap">{text(d)}</p>
        </Row>
      );
    case "answer":
      return (
        <Row event={event} label="Your answer">
          <p className="break-words whitespace-pre-wrap">{text(d)}</p>
        </Row>
      );
    case "follow_up":
      return (
        <Row event={event} label="Your follow-up">
          <p className="break-words whitespace-pre-wrap">{text(d)}</p>
        </Row>
      );
    case "usage":
      return (
        <Row event={event} label="Usage">
          <span className="text-muted-foreground">
            {[d.input_tokens != null ? `${String(d.input_tokens)} tokens in` : "", d.output_tokens != null ? `${String(d.output_tokens)} out` : ""]
              .filter(Boolean)
              .join(", ") || "Reported by the agent"}
          </span>
        </Row>
      );
    case "approval":
      return (
        <Row event={event} label="Approval">
          <span>
            {text(d, "tool") ? <code className="font-mono text-caption">{text(d, "tool")}</code> : "A request"}{" "}
            <span className="text-muted-foreground">was {text(d, "status") || "updated"}</span>
          </span>
        </Row>
      );
    case "stderr":
      return (
        <Row event={event} label="Agent log">
          <Fold summary={<span className="text-muted-foreground">Error output (open to read)</span>}>{text(d)}</Fold>
        </Row>
      );
    default:
      return (
        <Row event={event} label={event.kind === "system" || event.kind === "note" ? "Note" : event.kind.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase())}>
          <p className="text-muted-foreground">{text(d) || pretty(d)}</p>
        </Row>
      );
  }
}

export function Timeline({ events }: { events: readonly HandoffEvent[] }) {
  if (!events.length) return <p className="text-small text-muted-foreground">Nothing has been reported yet.</p>;
  return (
    <ol className="border-t border-rule" aria-label="Timeline">
      {events.map((e) => (
        <TimelineRow key={e.seq} event={e} />
      ))}
    </ol>
  );
}
