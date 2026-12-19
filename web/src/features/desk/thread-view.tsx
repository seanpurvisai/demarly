"use client";
// The open thread: header, the transcript as a register, and the composer. Loaded once, then kept
// current by the thread's event stream.
import Link from "next/link";
import { useLayoutEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { AgentLogo } from "@/features/agents/agent-logo";
import { useAgents } from "@/features/agents/hooks";
import { LoadError, errorText } from "@/features/handoffs/load-error";
import { useApi } from "@/lib/swr";
import { ORCHESTRATOR_NAME } from "@/lib/brand";

import { deskApi, deskPaths } from "./api";
import { Composer, type ComposerBlock } from "./composer";
import { EntryView } from "./entries";
import { refreshDesk, useLiveThread } from "./hooks";
import { replyTarget } from "./messages";
import { ResultReview } from "./result-review";
import { NEW_THREAD_HREF } from "./threads-rail";
import type { Entry, Message, ReviewRequest, Thread } from "./types";

const quiet = { revalidateOnFocus: false, revalidateOnReconnect: false } as const;
const NEAR_BOTTOM = 80;

export function EmptyDesk() {
  const { data: agents } = useAgents();
  const team = (agents ?? []).filter((a) => !a.is_orchestrator).slice(0, 8);
  return (
    <div className="mx-auto flex max-w-md flex-col items-center gap-3 py-6 text-center">
      <AgentLogo is_orchestrator size={52} />
      <h2 className="mt-1 font-display text-section">{`Tell ${ORCHESTRATOR_NAME} what needs doing.`}</h2>
      <p className="text-small text-muted-foreground">
        It picks the right agent and hands the work off. Start with @ and a name to choose one yourself.
      </p>
      {team.length ? (
        <ul className="mt-2 flex flex-wrap justify-center gap-1.5" aria-label="Agents you can hand work to">
          {team.map((a) => (
            <li key={a.id} className="inline-flex items-center gap-1.5 rounded-full border border-rule bg-surface py-1 pr-2.5 pl-1 text-caption">
              <AgentLogo {...a} size={20} />
              {a.name}
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

/** Loads a thread and its messages, then hands over to the live view. */
export function ThreadPane({ threadId, actions }: { threadId: string; actions?: React.ReactNode }) {
  const thread = useApi<Thread>(deskPaths.thread(threadId));
  const messages = useApi<Message[]>(deskPaths.messages(threadId), quiet);

  if (thread.error && !thread.data) {
    return (
      <div className="flex flex-1 flex-col gap-3 p-6">
        <LoadError error={thread.error} what="this thread" onRetry={() => void thread.mutate()} />
        <p className="text-small">
          <Link href={NEW_THREAD_HREF} className="text-accent underline underline-offset-4">
            Start a new thread
          </Link>
        </p>
      </div>
    );
  }
  if (messages.error && !messages.data) {
    return (
      <div className="flex flex-1 flex-col gap-3 p-6">
        <LoadError error={messages.error} what="the messages" onRetry={() => void messages.mutate()} />
      </div>
    );
  }
  if (!thread.data || !messages.data) {
    return (
      <div className="flex flex-1 flex-col gap-4 p-6" aria-busy="true">
        <Skeleton className="h-5 w-1/3" />
        <Skeleton className="h-16 w-full" />
        <Skeleton className="h-24 w-full" />
      </div>
    );
  }
  return <LiveThread key={threadId} thread={thread.data} initial={messages.data} actions={actions} />;
}

function LiveThread({ thread, initial, actions }: { thread: Thread; initial: Message[]; actions?: React.ReactNode }) {
  const { state, status, send, review, retry, discard, applyHandoff } = useLiveThread(thread.id, initial);
  const agents = useAgents();
  const [source, setSource] = useState<Entry | null>(null);
  const [pendingReview, setPendingReview] = useState<ReviewRequest | null>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const [pinned, setPinned] = useState(true);
  const [anchorLen, setAnchorLen] = useState(0);
  const [restoring, setRestoring] = useState(false);
  const [restoreError, setRestoreError] = useState<string | null>(null);

  const entries = state.entries;
  const unseen = pinned ? 0 : Math.max(0, entries.length - anchorLen);

  // Stay at the bottom unless the reader has scrolled up.
  useLayoutEffect(() => {
    const el = scroller.current;
    if (el && pinned) el.scrollTop = el.scrollHeight;
  }, [state, pinned]);

  const onScroll = () => {
    const el = scroller.current;
    if (!el) return;
    const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < NEAR_BOTTOM;
    if (atBottom !== pinned) {
      setPinned(atBottom);
      if (!atBottom) setAnchorLen(entries.length);
    }
  };

  const jump = () => {
    setPinned(true);
    const el = scroller.current;
    if (el) el.scrollTop = el.scrollHeight;
  };

  const archived = !!thread.archived_at;
  const block: ComposerBlock = archived
    ? {
        title: "This thread is archived",
        body: restoreError ?? "Restore it to keep going.",
        action: {
          label: restoring ? "Restoring" : "Restore thread",
          onClick: () => {
            setRestoring(true);
            setRestoreError(null);
            deskApi
              .updateThread(thread.id, { archived: false })
              .then(() => refreshDesk())
              .catch((err: unknown) => setRestoreError(errorText(err)))
              .finally(() => setRestoring(false));
          },
        },
      }
    : null;

  return (
    <>
      <header className="flex min-h-14 flex-wrap items-center gap-x-4 gap-y-2 border-b border-rule px-4 py-2.5 md:px-6">
        <h1 className="min-w-0 flex-1 truncate font-display text-section">{thread.title.trim() || "New thread"}</h1>
        {status === "reconnecting" ? <span className="text-caption text-muted-foreground">Reconnecting. New entries will appear when it is back.</span> : null}
        {actions}
      </header>

      <div className="relative min-h-0 flex-1">
        <div ref={scroller} onScroll={onScroll} className="h-full overflow-y-auto px-4 md:px-6" role="log" aria-label="Transcript" aria-live="polite">
          {entries.length === 0 ? (
            <div className="py-12">
              <EmptyDesk />
            </div>
          ) : (
            <div className="mx-auto max-w-[52rem] py-3">
              {entries.map((entry) => (
                <EntryView key={entry.id} entry={entry} live={state.handoffs} onRetry={retry} onDiscard={discard}
                  onHandoff={applyHandoff} onReview={!archived && agents.data ? setSource : undefined} />
              ))}
            </div>
          )}
        </div>
        {unseen > 0 ? (
          <div className="pointer-events-none absolute inset-x-0 bottom-3 flex justify-center">
            <Button variant="secondary" size="sm" className="pointer-events-auto bg-surface" onClick={jump}>
              New entries ({unseen})
            </Button>
          </div>
        ) : null}
      </div>

      {source && !archived ? (
        <ResultReview
          source={source}
          retry={pendingReview?.result_id === source.id ? pendingReview : null}
          agents={agents.data ?? []}
          onClose={() => setSource(null)}
          onSend={async (request) => {
            setPendingReview(request);
            try {
              await review(request);
            } catch (error) {
              void agents.mutate();
              throw error;
            }
            setPendingReview(null);
            jump();
          }}
        />
      ) : null}
      <Composer
        agents={agents.data}
        agentsError={!!agents.error && !agents.data}
        openHandoff={replyTarget(state.handoffs)}
        block={block}
        autoFocus
        onSend={(text) => {
          setPinned(true);
          return send(text);
        }}
      />
    </>
  );
}
