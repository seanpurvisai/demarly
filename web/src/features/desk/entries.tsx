"use client";
// Every message kind as its own entry: the orchestrator with the Demarly mark, agents with their logos.
import { FileText } from "lucide-react";
import Link from "@/lib/workspace";

import { Button } from "@/components/ui/button";
import { IdTag } from "@/components/ui/id-tag";
import { Notice } from "@/components/ui/notice";
import { StatusPill } from "@/components/ui/status-pill";
import { ApprovalCard } from "@/features/connectors";
import type { Approval } from "@/features/connectors/types";
import { ReplyBox } from "@/features/handoffs/answer-box";
import { STOP_UNCONFIRMED_LABEL, costLabel, isTerminal } from "@/features/handoffs/logic";
import { RichText } from "@/features/handoffs/markdown";
import type { Handoff } from "@/features/handoffs/types";
import { AgentLogo } from "@/features/agents/agent-logo";
import { pageHref } from "@/features/knowledge/api";
import { CitationTag } from "@/features/knowledge/citation-tag";
import { ORCHESTRATOR_NAME } from "@/lib/brand";
import { useApi } from "@/lib/swr";

import { AgentAvatar, AgentRef, useAgent } from "./agent-chip";
import { ChoiceEntry } from "./choice-entry";
import { EntryFrame } from "./entry-frame";
import { HandoffTicket } from "./handoff-ticket";
import { handoffFor } from "./messages";
import { isPreparedReply, linkedPages } from "./replay";
import type { Entry } from "./types";

/** Citation ids from `data.citations`, which may be plain ids or objects carrying one. */
export function citationIds(raw: unknown): { id: string; pageId: string | null }[] {
  if (!Array.isArray(raw)) return [];
  const out: { id: string; pageId: string | null }[] = [];
  for (const c of raw) {
    if (typeof c === "string" && c) out.push({ id: c, pageId: null });
    else if (c && typeof c === "object") {
      const o = c as Record<string, unknown>;
      const id = typeof o.citation_id === "string" ? o.citation_id : typeof o.id === "string" ? o.id : "";
      if (id) out.push({ id, pageId: typeof o.page_id === "string" ? o.page_id : null });
    }
  }
  return out;
}

function Citations({ raw }: { raw: unknown }) {
  const ids = citationIds(raw);
  if (!ids.length) return null;
  return (
    <ul className="mt-2 flex flex-wrap gap-x-4 gap-y-1" aria-label="Citations">
      {ids.map((c) => (
        <li key={c.id}>
          <CitationTag id={c.id} pageId={c.pageId} />
        </li>
      ))}
    </ul>
  );
}

function UserEntry({ entry, onRetry, onDiscard }: { entry: Entry; onRetry: (id: string) => void; onDiscard: (id: string) => void }) {
  return (
    <EntryFrame
      kind="user"
      label="You"
      time={entry.created_at}
      aside={entry.pending ? <span className="text-subtle-foreground">Sending</span> : entry.failed ? <span className="font-semibold text-danger">Not sent</span> : null}
    >
      {entry.data.review ? (
        <p className="mb-1.5 text-small text-muted-foreground">
          Asked <strong className="text-foreground">{entry.data.review.reviewer}</strong> to review{" "}
          <Link className="text-accent underline-offset-4 hover:underline" href={`/handoffs/${encodeURIComponent(entry.data.review.source.handoff)}`}>
            {entry.data.review.source.agent}’s result
          </Link>
          {entry.data.review.source.truncated ? " (excerpt)" : null}
          {entry.data.review.include_brief ? " with the original task" : null}
        </p>
      ) : null}
      <p className="text-body break-words whitespace-pre-wrap">{entry.body}</p>
      {entry.failed ? (
        <div className="mt-2 flex flex-wrap items-center gap-3">
          <p className="text-small text-danger">{entry.failed}</p>
          <Button size="sm" variant="secondary" onClick={() => onRetry(entry.id)}>
            Send again
          </Button>
          <Button size="sm" variant="ghost" onClick={() => onDiscard(entry.id)}>
            Discard
          </Button>
        </div>
      ) : null}
    </EntryFrame>
  );
}

function PageLinks({ raw }: { raw: unknown }) {
  const pages = linkedPages(raw);
  if (!pages.length) return null;
  return (
    <ul className="mt-2 flex flex-wrap gap-x-4 gap-y-1" aria-label="Knowledge pages">
      {pages.map((page) => (
        <li key={page.id} className="min-w-0">
          <Link href={pageHref(page.id)} className="inline-flex items-center gap-1.5 text-small text-accent underline-offset-4 hover:underline">
            <FileText className="size-3.5 shrink-0" aria-hidden="true" /> {page.title}
          </Link>
        </li>
      ))}
    </ul>
  );
}

type ResultProps = { entry: Entry; handoff: Handoff | null; onReview?: (entry: Entry) => void };

/** Offered on an agent's completed result, when this thread can take a review. */
function ReviewButton({ entry, handoff, onReview }: ResultProps) {
  if (!onReview || (entry.data.outcome ?? "done") !== "done" || entry.author_type !== "agent" || !entry.author_id) return null;
  if (!entry.data.summary?.trim() || handoff?.state !== "done") return null;
  return <Button variant="secondary" size="sm" aria-haspopup="dialog" onClick={() => onReview(entry)}>Ask another agent</Button>;
}

/** A completed result in a prepared thread: the agent speaks under its own name, as in a group chat. */
function PreparedReply({ entry, handoff, onReview }: ResultProps) {
  const agent = useAgent(handoff?.agent_id ?? entry.author_id);
  return (
    <EntryFrame
      kind="result"
      label={agent ? <Link href={`/agents/${agent.id}`} className="hover:underline">{agent.name}</Link> : handoff?.agent_name ?? "Agent"}
      time={entry.created_at}
      avatar={<AgentAvatar agent={agent} />}
      aside={
        handoff ? (
          <Link href={`/handoffs/${handoff.public_id}`} className="ml-auto text-subtle-foreground underline-offset-4 hover:underline">
            Open {handoff.display_id}
          </Link>
        ) : null
      }
    >
      <RichText source={entry.body || "Done."} />
      <PageLinks raw={entry.data.pages} />
      <Citations raw={entry.data.citations} />
      <div className="mt-2 empty:hidden">
        <ReviewButton entry={entry} handoff={handoff} onReview={onReview} />
      </div>
    </EntryFrame>
  );
}

function ResultEntry({ entry, handoff, onReview }: ResultProps) {
  const outcome = typeof entry.data.outcome === "string" ? entry.data.outcome : "done";
  const agent = useAgent(handoff?.agent_id);
  const done = outcome === "done";
  const cost = handoff && isTerminal(handoff.state) ? costLabel(handoff) : "cost not reported";
  const failed = outcome === "failed" || outcome === "expired";
  // This entry is a snapshot: a closed handoff whose note is its error never confirmed the stop.
  const stopUnconfirmed = outcome === "cancelled" && !!entry.data.error && entry.data.error === entry.body;
  return (
    <EntryFrame
      kind="result"
      label={done ? "Result" : "Handoff ended"}
      time={entry.created_at}
      avatar={<AgentAvatar agent={agent} />}
      aside={
        <>
          <span className="inline-flex items-center gap-1.5 text-muted-foreground">
            via <AgentRef agentId={handoff?.agent_id} name={handoff?.agent_name ?? "the agent"} size={16} />
          </span>
          {handoff ? <IdTag id={handoff.display_id} /> : null}
          {!done ? <StatusPill status={outcome} label={stopUnconfirmed ? STOP_UNCONFIRMED_LABEL : undefined} variant="plain" /> : null}
        </>
      }
    >
      <div className={failed ? "rounded-lg border border-danger/30 bg-danger-soft px-4 py-3" : "rounded-lg border border-rule bg-surface px-4 py-3 shadow-xs"}>
        {done ? (
          <RichText source={entry.body || "Done."} />
        ) : (
          <p className={failed ? "text-body break-words text-danger" : "text-body break-words"}>{entry.body}</p>
        )}
        <Citations raw={entry.data.citations} />
      </div>
      <p className="mt-2 flex flex-wrap items-center gap-x-3 text-caption text-subtle-foreground">
        <ReviewButton entry={entry} handoff={handoff} onReview={onReview} />
        <span className="tabular">{cost}</span>
        {handoff ? (
          <Link href={`/handoffs/${handoff.public_id}`} className="text-accent underline-offset-4 hover:underline">
            Open {handoff.display_id}
          </Link>
        ) : null}
      </p>
    </EntryFrame>
  );
}

function QuestionEntry({ entry, handoff, onHandoff }: { entry: Entry; handoff: Handoff | null; onHandoff: (h: Handoff) => void }) {
  const qid = entry.data.question_id;
  const q = handoff?.question ?? null;
  const agent = useAgent(handoff?.agent_id);
  const current = !!handoff && handoff.state === "needs_input" && !!q && (!qid || q.id === qid) && q.answer == null;
  const answered = !!q && (!qid || q.id === qid) && q.answer != null;
  return (
    <EntryFrame
      kind="question"
      label={`${agent?.name ?? handoff?.agent_name ?? "An agent"} asks`}
      time={entry.created_at}
      avatar={<AgentAvatar agent={agent} />}
      aside={handoff ? <IdTag id={handoff.display_id} /> : null}
    >
      <div className={current ? "rounded-lg border border-attention/40 bg-surface px-4 py-3 shadow-xs" : "rounded-lg border border-rule bg-surface px-4 py-3"}>
        <p className="text-body break-words whitespace-pre-wrap">{entry.body}</p>
        <div className="mt-3">
          {current && handoff ? (
            <ReplyBox handoff={handoff} mode="answer" compact onSent={onHandoff} />
          ) : answered && q ? (
            <p className="rounded-md bg-surface-muted px-3 py-2 text-small break-words whitespace-pre-wrap">
              <span className="font-semibold">Your answer: </span>
              {q.answer}
            </p>
          ) : handoff ? (
            <p className="text-small text-muted-foreground">
              {isTerminal(handoff.state) ? "This handoff has ended, so the question is closed." : "Not waiting on this question any more."}
            </p>
          ) : null}
        </div>
      </div>
    </EntryFrame>
  );
}

function ApprovalEntry({ entry }: { entry: Entry }) {
  const id = entry.data.approval_id ?? entry.data.approval?.id ?? null;
  const { data, error } = useApi<Approval>(id ? `/approvals/${encodeURIComponent(id)}` : null);
  const approval = data ?? entry.data.approval ?? null;
  return (
    <EntryFrame kind="approval" label="Approval needed" time={entry.created_at} avatar={<AgentLogo is_orchestrator size={28} />}>
      <div>
        {approval ? (
          <ApprovalCard approval={approval} />
        ) : error ? (
          <Notice tone="attention" title="This approval could not be loaded">
            {entry.body || "Open Connectors to see what is waiting."}
          </Notice>
        ) : (
          <p className="text-body break-words">{entry.body || "An approval is waiting."}</p>
        )}
      </div>
    </EntryFrame>
  );
}

export function EntryView({
  entry,
  prepared = false,
  live,
  onRetry,
  onDiscard,
  onReview,
  onHandoff,
}: {
  entry: Entry;
  /** The entry belongs to a prepared demo thread (see replay.ts). */
  prepared?: boolean;
  live: Record<string, Handoff>;
  onRetry: (id: string) => void;
  onDiscard: (id: string) => void;
  onReview?: (entry: Entry) => void;
  onHandoff: (h: Handoff) => void;
}) {
  const handoff = handoffFor(entry, live);
  switch (entry.kind) {
    case "user":
      return <UserEntry entry={entry} onRetry={onRetry} onDiscard={onDiscard} />;
    case "orchestrator":
      return (
        <EntryFrame kind="orchestrator" label={ORCHESTRATOR_NAME} time={entry.created_at} avatar={<AgentLogo is_orchestrator size={28} />}>
          <RichText source={entry.body} />
          <Citations raw={entry.data.citations} />
          {handoff ? (
            <p className="mt-1.5 text-caption">
              <Link href={`/handoffs/${handoff.public_id}`} className="text-accent underline-offset-4 hover:underline">
                Open {handoff.display_id}
              </Link>
            </p>
          ) : null}
        </EntryFrame>
      );
    case "system":
      return (
        <EntryFrame kind="system" label="System" time={entry.created_at} quiet>
          <p className="text-small break-words whitespace-pre-wrap text-muted-foreground">{entry.body}</p>
        </EntryFrame>
      );
    case "handoff":
      return (
        <EntryFrame kind="handoff" label={ORCHESTRATOR_NAME} time={entry.created_at} avatar={<AgentLogo is_orchestrator size={28} />} aside={<span className="text-muted-foreground">handed this off</span>}>
          {handoff ? (
            <HandoffTicket handoff={handoff} onChanged={onHandoff} />
          ) : (
            <p className="text-small text-muted-foreground">{entry.body || "A handoff was created."}</p>
          )}
        </EntryFrame>
      );
    case "result":
      if (prepared && isPreparedReply(entry)) return <PreparedReply entry={entry} handoff={handoff} onReview={onReview} />;
      return <ResultEntry entry={entry} handoff={handoff} onReview={onReview} />;
    case "question":
      return <QuestionEntry entry={entry} handoff={handoff} onHandoff={onHandoff} />;
    case "choice":
      return (
        <EntryFrame kind="choice" label={ORCHESTRATOR_NAME} time={entry.created_at} avatar={<AgentLogo is_orchestrator size={28} />}>
          <ChoiceEntry entry={entry} />
        </EntryFrame>
      );
    case "approval":
      return <ApprovalEntry entry={entry} />;
    default:
      return (
        <EntryFrame kind="system" label="Entry" time={entry.created_at} quiet>
          <p className="text-small break-words whitespace-pre-wrap text-muted-foreground">{entry.body}</p>
        </EntryFrame>
      );
  }
}
