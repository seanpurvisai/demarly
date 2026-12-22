"use client";
// "Needs you": what is waiting on the user, in the server's order. Each item can be dealt with in
// place or opened in its thread.
import { Check, TriangleAlert, X } from "lucide-react";
import Link, { useSample } from "@/lib/workspace";
import { useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { ApprovalCard } from "@/features/connectors";
import { ReplyBox } from "@/features/handoffs/answer-box";
import { handoffsApi } from "@/features/handoffs/api";
import { refreshHandoffs } from "@/features/handoffs/hooks";
import { LoadError, errorText } from "@/features/handoffs/load-error";
import { formatRelative } from "@/lib/format";
import type { ApiError } from "@/lib/api";

import { AgentAvatar, useAgent } from "./agent-chip";
import { refreshDesk } from "./hooks";
import { threadHref } from "./routes";
import type { NeedsYou, NeedsYouItem } from "./types";

function Where({ item }: { item: NeedsYouItem }) {
  return (
    <span className="flex flex-wrap items-center gap-x-3 text-caption">
      {item.thread_id ? (
        <Link href={threadHref(item.thread_id)} className="text-accent underline underline-offset-4">
          Open thread
        </Link>
      ) : null}
      {item.handoff ? (
        <Link href={`/handoffs/${item.handoff.public_id}`} className="text-accent underline underline-offset-4">
          Open {item.handoff.display_id}
        </Link>
      ) : null}
    </span>
  );
}

function Item({ item }: { item: NeedsYouItem }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const failure = item.kind === "failure";
  const agentFor = useAgent(item.agent_id ?? item.handoff?.agent_id);
  const Glyph = failure ? X : TriangleAlert;
  const kindLabel = item.kind === "approval" ? "Approval" : item.kind === "question" ? "Question" : item.handoff?.state === "expired" ? "Expired" : "Failed";

  const acknowledge = async () => {
    if (!item.handoff) return;
    setBusy(true);
    setError(null);
    try {
      await handoffsApi.acknowledge(item.handoff.id);
      await Promise.all([refreshHandoffs(), refreshDesk()]);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  if (item.kind === "approval" && item.approval) {
    return (
      <li className="flex flex-col gap-2">
        <ApprovalCard approval={item.approval} />
        <Where item={item} />
      </li>
    );
  }

  return (
    <li className="flex flex-col gap-2 rounded-lg border border-rule bg-surface p-3 shadow-xs">
      <p className="flex items-center gap-2 text-caption">
        <span className={`inline-flex h-5.5 items-center gap-1 rounded-full px-2 font-medium ${failure ? "bg-danger-soft text-danger" : "bg-attention-soft text-attention"}`}>
          <Glyph className="size-3.5" strokeWidth={2.25} aria-hidden="true" />
          {kindLabel}
        </span>
        {item.created_at ? <span className="tabular text-subtle-foreground">{formatRelative(item.created_at)}</span> : null}
      </p>

      <p className="flex items-start gap-2 text-small font-semibold break-words">
        {item.agent_id || item.handoff?.agent_id ? (
          <span className="mt-px shrink-0">
            <AgentAvatar agent={agentFor} size={20} />
          </span>
        ) : null}
        <span className="min-w-0">{item.title}</span>
      </p>
      {item.detail ? <p className="text-small break-words whitespace-pre-wrap text-muted-foreground">{item.detail}</p> : null}
      {item.kind === "question" && item.handoff ? <ReplyBox handoff={item.handoff} mode="answer" compact onSent={() => void refreshDesk()} /> : null}
      {failure && item.handoff ? (
        <div>
          <Button variant="secondary" size="sm" pending={busy} onClick={() => void acknowledge()}>
            Acknowledge
          </Button>
        </div>
      ) : null}
      {error ? <p className="text-caption text-danger">{error}</p> : null}
      <Where item={item} />
    </li>
  );
}

export function NeedsYouPanel({ data, error, isLoading, onRetry }: { data: NeedsYou | undefined; error?: ApiError; isLoading: boolean; onRetry: () => void }) {
  const sample = useSample();
  const [all, setAll] = useState(false);
  return (
    <section aria-label="Needs you" className="flex h-full min-h-0 flex-col">
      <div className="flex items-center justify-between gap-2 px-4 pt-4 pb-2">
        <h2 className="font-display text-section">Needs you</h2>
        {data ? <Badge variant={data.counts.total ? "attention" : "neutral"}>{data.counts.total}</Badge> : null}
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto">
        {error && !data ? (
          <div className="p-4">
            <LoadError error={error} what="what needs you" onRetry={onRetry} />
          </div>
        ) : isLoading || !data ? (
          <div className="flex flex-col gap-3 p-4" aria-busy="true">
            <Skeleton className="h-4 w-1/2" />
            <Skeleton className="h-16 w-full" />
          </div>
        ) : data.items.length === 0 ? (
          <div className="m-3 flex flex-col items-center gap-2 rounded-lg border border-dashed border-rule-strong px-4 py-8 text-center">
            <span className="flex size-9 items-center justify-center rounded-full bg-success-soft text-success">
              <Check className="size-4.5" aria-hidden="true" />
            </span>
            {sample ? (
              <>
                <p className="text-small font-medium">No open questions in chat</p>
                <Link href="/connectors?tab=approvals" className="text-small text-accent underline underline-offset-4">
                  View approvals in Connections
                </Link>
              </>
            ) : (
              <>
                <p className="text-small font-medium">All clear</p>
                <p className="text-caption text-muted-foreground">Approvals, questions from agents and failed handoffs show up here.</p>
              </>
            )}
          </div>
        ) : (
          <>
            <ul className="flex flex-col gap-2 px-3 py-1">
              {(all ? data.items : data.items.slice(0, data.visible)).map((item) => (
                <Item key={item.key} item={item} />
              ))}
            </ul>
            {data.hidden > 0 ? (
              <div className="px-4 py-3">
                <Button variant="ghost" size="sm" onClick={() => setAll((a) => !a)}>
                  {all ? "Show fewer" : `Show ${data.hidden} more`}
                </Button>
              </div>
            ) : null}
          </>
        )}
      </div>
    </section>
  );
}
