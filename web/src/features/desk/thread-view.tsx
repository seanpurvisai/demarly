"use client";
// The open thread: header, the transcript as a register, and the composer. Loaded once, then kept
// current by the thread's event stream.
import { RotateCcw, SkipForward } from "lucide-react";
import Link, { useSample } from "@/lib/workspace";
import { useEffect, useLayoutEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { AgentLogo } from "@/features/agents/agent-logo";
import { useAgents } from "@/features/agents/hooks";
import { LoadError, errorText } from "@/features/handoffs/load-error";
import { useApi } from "@/lib/swr";
import { ORCHESTRATOR_NAME } from "@/lib/brand";

import { deskPaths } from "./api";
import { Composer, type ComposerBlock } from "./composer";
import { EntryView } from "./entries";
import { useDeskClient, useLiveThread } from "./hooks";
import { replyCandidates } from "./messages";
import { preparedConversation, replayDelay } from "./replay";
import { ResultReview } from "./result-review";
import { NEW_THREAD_HREF } from "./routes";
import type { Entry, Message, ReviewRequest, Thread } from "./types";

const quiet = { revalidateOnFocus: false, revalidateOnReconnect: false } as const;
const NEAR_BOTTOM = 80;

export function EmptyDesk() {
  return (
    <div className="mx-auto flex max-w-lg flex-col items-center gap-3 px-4 pb-5 text-center">
      <AgentLogo is_orchestrator size={64} />
      <h2 className="mt-2 font-display text-[1.75rem] leading-9 tracking-[-0.035em]">What needs doing?</h2>
      <p className="text-body text-muted-foreground">
        Let {ORCHESTRATOR_NAME} choose an agent or type @ to pick one.
      </p>
    </div>
  );
}

/** Loads a thread and its messages, then hands over to the live view. */
export function ThreadPane({ threadId, actions }: { threadId: string; actions?: React.ReactNode }) {
  const sample = useSample();
  const thread = useApi<Thread>(deskPaths.thread(threadId));
  const messages = useApi<Message[]>(deskPaths.messages(threadId), quiet);

  if (thread.error && !thread.data) {
    return (
      <div className="flex flex-1 flex-col gap-3 p-6">
        <div className="flex justify-end">{actions}</div>
        {sample && thread.error.status === 404 ? (
          <>
            <h1 className="text-section">This thread is no longer here</h1>
            <p className="text-small text-muted-foreground">Reloading the page resets conversations you create here.</p>
            <Link href="/desk" className="text-small text-accent underline underline-offset-4">
              Back to group chat
            </Link>
          </>
        ) : <LoadError error={thread.error} what="this thread" onRetry={() => void thread.mutate()} />}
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
        <div className="flex justify-end">{actions}</div>
        <LoadError error={messages.error} what="the messages" onRetry={() => void messages.mutate()} />
      </div>
    );
  }
  if (!thread.data || !messages.data) {
    return (
      <div className="flex flex-1 flex-col gap-4 p-6" aria-busy="true">
        <div className="flex items-center justify-between gap-4">
          <Skeleton className="h-5 w-1/3" />
          {actions}
        </div>
        <Skeleton className="h-16 w-full" />
        <Skeleton className="h-24 w-full" />
      </div>
    );
  }
  return <LiveThread key={threadId} thread={thread.data} initial={messages.data} actions={actions} />;
}

function LiveThread({ thread, initial, actions }: { thread: Thread; initial: Message[]; actions?: React.ReactNode }) {
  const { deskApi, refreshDesk } = useDeskClient();
  const { state, status, send, review, retry, discard, applyHandoff } = useLiveThread(thread.id, initial);
  const agents = useAgents();
  const [source, setSource] = useState<Entry | null>(null);
  const [pendingReview, setPendingReview] = useState<ReviewRequest | null>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const prepared = preparedConversation(state.entries);
  const entries = prepared ?? state.entries;
  // A prepared thread opens at its prompt; every other thread opens at the newest entry.
  const [pinned, setPinned] = useState(!prepared);
  const [anchorLen, setAnchorLen] = useState(entries.length);
  /** Entries shown so far while a prepared thread replays, else null. */
  const [reveal, setReveal] = useState<number | null>(null);
  const playing = reveal !== null;
  const visible = playing ? entries.slice(0, reveal) : entries;
  const [restoring, setRestoring] = useState(false);
  const [restoreError, setRestoreError] = useState<string | null>(null);

  const unseen = pinned || playing ? 0 : Math.max(0, entries.length - anchorLen);

  // Replay only reveals what is already loaded. It never sends, routes or approves anything.
  const delay = replayDelay(visible.at(-1));
  useEffect(() => {
    if (reveal === null) return;
    const timer = window.setTimeout(() => setReveal(reveal + 1 < entries.length ? reveal + 1 : null), delay);
    return () => window.clearTimeout(timer);
  }, [reveal, delay, entries.length]);

  // Stay at the bottom unless the reader has scrolled up.
  useLayoutEffect(() => {
    const el = scroller.current;
    if (el && pinned) el.scrollTop = el.scrollHeight;
  }, [state, pinned, reveal]);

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
      <header className="flex min-h-12 flex-wrap items-center gap-x-2 gap-y-2 border-b border-rule px-4 py-2 md:px-6">
        <h1 className="min-w-0 flex-1 truncate font-display text-section">{thread.title.trim() || "New thread"}</h1>
        {status === "reconnecting" ? <span className="text-caption text-muted-foreground">Reconnecting. New entries will appear when it is back.</span> : null}
        {prepared && entries.length > 1 ? (
          <Button
            variant="ghost"
            size="sm"
            className="desk-replay"
            aria-label={playing ? "Show all replies" : "Replay replies"}
            title={playing ? "Show all replies" : "Replay replies"}
            onClick={() => {
              setPinned(true);
              setReveal(playing ? null : 1);
            }}
          >
            {playing ? <SkipForward aria-hidden="true" /> : <RotateCcw aria-hidden="true" />}
            <span>{playing ? "Show all" : "Replay"}</span>
          </Button>
        ) : null}
        {actions}
      </header>

      <div className="relative min-h-0 flex-1" data-prepared={prepared ? "" : undefined}>
        <div ref={scroller} onScroll={onScroll} className="h-full overflow-y-auto px-4 md:px-6" role="log" aria-label="Transcript" aria-live="polite">
          {entries.length === 0 ? (
            <div className="py-12">
              <EmptyDesk />
            </div>
          ) : (
            <div className="mx-auto max-w-[52rem] py-3">
              {visible.map((entry) => (
                <EntryView key={entry.id} entry={entry} prepared={!!prepared} live={state.handoffs} onRetry={retry} onDiscard={discard}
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
            setReveal(null);
            jump();
          }}
        />
      ) : null}
      <Composer
        agents={agents.data}
        agentsError={!!agents.error && !agents.data}
        replyTargets={replyCandidates(state.handoffs)}
        block={block}
        autoFocus={!prepared}
        onSend={(text) => {
          setReveal(null);
          setPinned(true);
          return send(text);
        }}
      />
    </>
  );
}
