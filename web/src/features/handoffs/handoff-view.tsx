"use client";
// /handoffs/[id]: the receipt for one handoff, live. Header facts, what was sent, the timeline,
// the result, and the few things the user can do (stop, answer, follow up, acknowledge).
import Link from "next/link";
import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Notice } from "@/components/ui/notice";
import { Page } from "@/components/ui/page";
import { PageHeader } from "@/components/ui/page-header";
import { AgentLogo } from "@/features/agents/agent-logo";
import { SectionSlug } from "@/components/ui/section-slug";
import { Skeleton } from "@/components/ui/skeleton";
import { StatusPill } from "@/components/ui/status-pill";
import { IdTag } from "@/components/ui/id-tag";
import { Working } from "@/components/ui/working";
import { CitationTag } from "@/features/knowledge/citation-tag";
import { formatDateTime, formatRelative } from "@/lib/format";
import { SURFACES } from "@/lib/brand";
import { useEventStream, type StreamEvent } from "@/lib/sse";
import { useApi } from "@/lib/swr";

import { agentLine, useAgentIndex } from "./agent-info";
import { handoffPaths, handoffsApi } from "./api";
import { ReplyBox } from "./answer-box";
import { refreshHandoffs, useNow } from "./hooks";
import { LoadError, errorText } from "./load-error";
import { STOP_NOTE, STOP_UNCONFIRMED_LABEL, allowedActions, costLabel, elapsedLabel, isOpen, mergeEvents, resultCitations, resultText, settledStopOutcome } from "./logic";
import { RichText } from "./markdown";
import { SentDetails } from "./sent-details";
import { StopButton } from "./stop-button";
import { Timeline } from "./timeline";
import type { Handoff, HandoffEvent } from "./types";

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-0.5 border-t border-rule py-2">
      <dt className="text-caption font-semibold text-muted-foreground">{label}</dt>
      <dd className="min-w-0 text-small">{children}</dd>
    </div>
  );
}

export function HandoffView({ id }: { id: string }) {
  const quiet = { revalidateOnFocus: false, revalidateOnReconnect: false } as const;
  const handoff = useApi<Handoff>(handoffPaths.one(id), quiet);
  const events = useApi<HandoffEvent[]>(handoffPaths.events(id) + "?limit=2000", quiet);

  const error = handoff.error ?? events.error;
  if (error && !handoff.data) {
    return (
      <Page>
        <PageHeader slug={<IdTag id={id} />} title={SURFACES.handoff} />
        <LoadError error={error} what="this handoff" onRetry={() => void Promise.all([handoff.mutate(), events.mutate()])} />
        <p className="mt-4 text-small">
          <Link href="/desk" className="text-accent underline underline-offset-4">
            Back to the desk
          </Link>
        </p>
      </Page>
    );
  }
  if (!handoff.data || !events.data) {
    return (
      <Page>
        <PageHeader slug={<IdTag id={id} />} title={SURFACES.handoff} />
        <div className="flex flex-col gap-3" aria-busy="true">
          <Skeleton className="h-5 w-1/2" />
          <Skeleton className="h-24 w-full" />
          <Skeleton className="h-40 w-full" />
        </div>
      </Page>
    );
  }
  return <LiveHandoff key={handoff.data.id} initial={handoff.data} initialEvents={events.data} />;
}

function newer(current: Handoff, incoming: Handoff): boolean {
  if (incoming.last_event_seq !== current.last_event_seq) return incoming.last_event_seq > current.last_event_seq;
  return incoming.state_version >= current.state_version;
}

function LiveHandoff({ initial, initialEvents }: { initial: Handoff; initialEvents: HandoffEvent[] }) {
  const [handoff, setHandoff] = useState(initial);
  const [events, setEvents] = useState(() => mergeEvents([], initialEvents));
  const agents = useAgentIndex();
  const lastSeq = initialEvents.reduce((n, e) => Math.max(n, e.seq), 0);
  const wasOpen = useRef(false);

  const { status } = useEventStream<{ event?: HandoffEvent; handoff?: Handoff }>(
    handoffPaths.stream(initial.id),
    (e: StreamEvent<{ event?: HandoffEvent; handoff?: Handoff }>) => {
      if (e.type === "event" && e.data?.event) {
        const ev = e.data.event;
        setEvents((cur) => mergeEvents(cur, [ev]));
      } else if (e.type === "handoff" && e.data?.handoff) {
        const next = e.data.handoff;
        setHandoff((cur) => (newer(cur, next) ? next : cur));
      }
    },
    { events: ["event", "handoff"], initialLastEventId: String(lastSeq) },
  );

  // After a dropped connection, read both again: handoff snapshots are not sequenced, so one could be missed.
  useEffect(() => {
    if (status !== "open") return;
    if (!wasOpen.current) {
      wasOpen.current = true;
      return;
    }
    void (async () => {
      try {
        const [h, ev] = await Promise.all([handoffsApi.get(initial.id), handoffsApi.events(initial.id, 0)]);
        setHandoff((cur) => (newer(cur, h) ? h : cur));
        setEvents((cur) => mergeEvents(cur, ev));
      } catch {
        // the stream keeps trying; the next event repairs the view
      }
    })();
  }, [status, initial.id]);

  const open = isOpen(handoff.state);
  const now = useNow(open);
  const { name, where, agent } = agentLine(handoff, agents);
  const actions = allowedActions(handoff, agent?.adapter_capabilities);
  const text = resultText(handoff);
  const cites = resultCitations(handoff);
  const finished = !open;
  const stopOutcome = settledStopOutcome(handoff);
  const pill = <StatusPill status={handoff.state} label={stopOutcome ? STOP_UNCONFIRMED_LABEL : undefined} animate={!stopOutcome} />;
  const [ackBusy, setAckBusy] = useState(false);
  const [ackError, setAckError] = useState<string | null>(null);

  const acknowledge = async () => {
    setAckBusy(true);
    setAckError(null);
    try {
      setHandoff(await handoffsApi.acknowledge(handoff.id));
      await refreshHandoffs();
    } catch (err) {
      setAckError(errorText(err));
    } finally {
      setAckBusy(false);
    }
  };

  return (
    <Page>
      <PageHeader
        slug={<IdTag id={handoff.display_id} copyable />}
        title={handoff.title}
        description={
          <span className="inline-flex flex-wrap items-center gap-x-2 gap-y-1">
            <AgentLogo {...(agent ?? { product: "custom" as const })} size={24} />
            <span>
              Handed to <span className="font-semibold text-foreground">{name}</span>
              {where ? <span> · {where}</span> : null}
            </span>
            {pill}
          </span>
        }
        actions={
          <>
            {handoff.thread_id ? (
              <Button variant="secondary" size="sm" render={<Link href={`/desk?thread=${handoff.thread_id}`} />} nativeButton={false}>
                Open thread
              </Button>
            ) : null}
            <StopButton handoff={handoff} caps={agent?.adapter_capabilities} adapterType={agent?.adapter_type} onChanged={setHandoff} />
          </>
        }
      />

      <dl className="mb-8 grid gap-x-8 sm:grid-cols-2 lg:grid-cols-3">
        <Fact label="Agent">
          <span className="inline-flex items-center gap-2">
            <AgentLogo {...(agent ?? { product: "custom" as const })} size={20} />
            <span className="font-semibold">{name}</span>
            {where ? <span className="text-muted-foreground">· {where}</span> : null}
          </span>
        </Fact>
        <Fact label="State">
          {pill}
        </Fact>
        <Fact label="Started">
          <span className="tabular" title={formatDateTime(handoff.created_at)}>
            {formatDateTime(handoff.sent_at ?? handoff.created_at)}
          </span>
          <span className="text-muted-foreground"> · {formatRelative(handoff.sent_at ?? handoff.created_at)}</span>
        </Fact>
        <Fact label={open ? "Elapsed" : "Took"}>
          <span className="tabular">{elapsedLabel(handoff, now) || "Not started"}</span>
        </Fact>
        <Fact label="Lease">
          {open && handoff.lease_expires_at ? (
            <span className="tabular" title={formatDateTime(handoff.lease_expires_at)}>
              Expires {formatRelative(handoff.lease_expires_at)}
            </span>
          ) : (
            <span className="text-muted-foreground">{open ? "No lease while it waits" : "Not held"}</span>
          )}
        </Fact>
        <Fact label="Cost">
          <span className="tabular">{costLabel(handoff)}</span>
        </Fact>
      </dl>

      <div className="flex max-w-[52rem] flex-col gap-10">
        {actions.showStopNote && stopOutcome ? (
          <Notice tone="attention" title={STOP_UNCONFIRMED_LABEL}>
            {stopOutcome}
          </Notice>
        ) : actions.showStopNote ? (
          <Notice tone="attention" title={STOP_NOTE}>
            This handoff ends when the agent confirms, or after it stays silent for ten minutes.
          </Notice>
        ) : null}

        {handoff.state === "needs_input" && handoff.question ? (
          <section aria-label="Question from the agent" className="flex flex-col gap-3">
            <SectionSlug>{name} is asking</SectionSlug>
            <p className="max-w-[46rem] text-body break-words whitespace-pre-wrap">{handoff.question.text}</p>
            {actions.answer ? <ReplyBox handoff={handoff} mode="answer" primary onSent={setHandoff} /> : null}
          </section>
        ) : null}

        {finished ? (
          <section aria-label="Result" className="flex flex-col gap-3">
            <SectionSlug>Result</SectionSlug>
            {handoff.state === "done" ? (
              <>
                <p className="flex items-center gap-1.5 text-caption text-muted-foreground">via <AgentLogo {...(agent ?? { product: "custom" as const })} size={16} /> <span className="font-medium text-foreground">{name}</span></p>
                {text ? <RichText source={text} /> : <p className="text-small text-muted-foreground">The agent finished without a written result.</p>}
                {cites.length ? (
                  <ul className="flex flex-wrap gap-x-4 gap-y-1">
                    {cites.map((c) => (
                      <li key={c}>
                        <CitationTag id={c} />
                      </li>
                    ))}
                  </ul>
                ) : null}
              </>
            ) : handoff.state === "cancelled" ? (
              <p className="text-small">{handoff.status_note ?? "Stopped before it finished."}</p>
            ) : (
              <Notice tone="danger" title={handoff.state === "expired" ? "This handoff expired" : "This handoff failed"}>
                {handoff.error ?? (handoff.state === "expired" ? "The agent did not take it up in time." : "The agent reported no reason.")}
              </Notice>
            )}
            {actions.acknowledge ? (
              <div className="flex flex-col gap-2">
                {ackError ? (
                  <Notice tone="danger" live title="Could not acknowledge">
                    {ackError}
                  </Notice>
                ) : null}
                <div>
                  <Button variant="secondary" size="sm" pending={ackBusy} onClick={() => void acknowledge()}>
                    Acknowledge
                  </Button>
                </div>
                <p className="text-caption text-muted-foreground">Acknowledging removes it from Needs you. The record stays.</p>
              </div>
            ) : null}
          </section>
        ) : null}

        <section aria-label="What was sent" className="flex flex-col gap-3">
          <SectionSlug>What was sent</SectionSlug>
          <SentDetails handoff={handoff} />
        </section>

        <section aria-label="Timeline" className="flex flex-col gap-3">
          <div className="flex items-center justify-between gap-3">
            <SectionSlug>Timeline</SectionSlug>
            {open ? <Working label={status === "open" ? "Live" : "Reconnecting"} /> : null}
          </div>
          <Timeline events={events} />
        </section>

        {actions.followUp && !actions.answer ? (
          <section aria-label="Follow up" className="flex flex-col gap-3">
            <SectionSlug>Follow up</SectionSlug>
            <p className="text-small text-muted-foreground">
              {name} receives this the next time it checks in{agent?.adapter_capabilities?.keeps_session ? ", in the same session" : ""}.
              {handoff.pending_follow_ups ? ` ${handoff.pending_follow_ups} not yet delivered.` : ""}
            </p>
            <ReplyBox handoff={handoff} mode="follow-up" primary onSent={setHandoff} />
          </section>
        ) : null}
      </div>
    </Page>
  );
}
