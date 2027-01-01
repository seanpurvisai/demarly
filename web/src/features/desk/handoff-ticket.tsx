"use client";
import "./desk.css";
// A handoff in the transcript: one bordered ticket per delegated task. The receipts (brief and
// context sent) open under it, so the user can see why the work went where it went.
import { ArrowUpRight, ChevronRight } from "lucide-react";
import Link from "@/lib/workspace";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { IdTag } from "@/components/ui/id-tag";
import { ShimmerText } from "@/components/ui/shimmer";
import { StatusPill } from "@/components/ui/status-pill";
import { AgentLogo } from "@/features/agents/agent-logo";
import { agentLine, useAgentIndex } from "@/features/handoffs/agent-info";
import { useNow } from "@/features/handoffs/hooks";
import { STOP_UNCONFIRMED_LABEL, allowedActions, elapsedLabel, isOpen, settledStopOutcome } from "@/features/handoffs/logic";
import { SentDetails } from "@/features/handoffs/sent-details";
import { StopButton, StopNote } from "@/features/handoffs/stop-button";
import type { Handoff } from "@/features/handoffs/types";
import { formatRelative, formatTime } from "@/lib/format";
import { cn } from "@/lib/utils";

import { manualDeliveryNotice } from "./delivery";

/** The one line under the title: the latest thing worth knowing. */
export function ticketLine(h: Handoff, agentName: string): { text: string; tone: "normal" | "attention" | "danger" } {
  switch (h.state) {
    case "queued":
      return { text: `Waiting to be sent to ${agentName}.`, tone: "normal" };
    case "sent":
      return { text: h.progress?.text ?? `Sent to ${agentName} at ${formatTime(h.sent_at ?? h.created_at)}. Waiting for it to accept.`, tone: "normal" };
    case "accepted":
    case "working":
      return { text: h.progress?.text ?? `${agentName} has it and is working.`, tone: "normal" };
    case "needs_input":
      return { text: `${agentName} is waiting for your answer.`, tone: "attention" };
    case "stop_requested":
      return { text: settledStopOutcome(h) ?? h.progress?.text ?? "Waiting for the agent to confirm.", tone: "normal" };
    case "done":
      return { text: h.finished_at ? `Finished ${formatRelative(h.finished_at)}.` : "Finished.", tone: "normal" };
    case "failed":
      return { text: h.error ?? "The handoff failed.", tone: "danger" };
    case "expired":
      return { text: h.error ?? "Nobody took it up in time. Nothing was done.", tone: "danger" };
    case "cancelled":
      return { text: h.status_note ?? "Stopped before it finished.", tone: "normal" };
    default:
      return { text: "", tone: "normal" };
  }
}

export function HandoffTicket({ handoff, onChanged }: { handoff: Handoff; onChanged?: (next: Handoff) => void }) {
  const [open, setOpen] = useState(false);
  const agents = useAgentIndex();
  const live = isOpen(handoff.state);
  const now = useNow(live);
  const { name, where, agent } = agentLine(handoff, agents);
  const actions = allowedActions(handoff, agent?.adapter_capabilities);
  const line = ticketLine(handoff, name);
  const stopOutcome = settledStopOutcome(handoff);
  const delivery = manualDeliveryNotice(handoff, name, agent);
  const panelId = `ticket-${handoff.id}`;

  const working = handoff.state === "working" || handoff.state === "accepted" || (handoff.state === "sent" && !delivery);
  return (
    <section
      aria-label={`Handoff ${handoff.display_id}`}
      data-live={live || undefined}
      data-state={handoff.state}
      className={cn(
        "desk-ticket relative overflow-hidden rounded-lg border bg-surface shadow-xs",
        live ? "border-accent/45" : "border-rule",
        handoff.state === "needs_input" && "border-attention/50",
        (handoff.state === "failed" || handoff.state === "expired") && "border-danger/40",
      )}
    >
      {working ? <span className="desk-ticket-run" aria-hidden="true" /> : null}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 px-4 pt-3 pb-2">
        <AgentLogo {...(agent ?? { product: "custom" as const })} size={30} />
        <span className="min-w-0 flex-1">
          <span className="block truncate text-small font-semibold">{name}</span>
          <span className="flex items-center gap-2 text-caption text-muted-foreground">
            <IdTag id={handoff.display_id} />
            {where ? <span className="truncate">{where}</span> : null}
          </span>
        </span>
        <StatusPill status={handoff.state} label={stopOutcome ? STOP_UNCONFIRMED_LABEL : undefined} animate={!stopOutcome} />
      </div>
      <div className="flex flex-col gap-1 px-4 pb-3">
        <p className="text-body font-medium break-words">{handoff.title}</p>
        <p
          className={cn(
            "text-small break-words",
            line.tone === "attention" && "text-attention",
            line.tone === "danger" && "text-danger",
            line.tone === "normal" && "text-muted-foreground",
          )}
        >
          {delivery?.text ?? (working && line.tone === "normal" ? <ShimmerText duration={2.4}>{line.text}</ShimmerText> : line.text)}
        </p>
        {delivery?.setupHref ? (
          <Link href={delivery.setupHref} className="self-start text-small text-accent underline underline-offset-4">Set up wake</Link>
        ) : null}
        <StopNote handoff={handoff} />
      </div>
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 border-t border-rule bg-surface-muted/60 px-2 py-1.5">
        <span className="tabular px-2 text-caption text-muted-foreground" aria-label="Elapsed time">
          {delivery ? "Waiting " : stopOutcome && live ? "Open " : live ? "Running " : "Took "}
          {elapsedLabel(handoff, now) || "0 s"}
        </span>
        <Button variant="ghost" size="sm" aria-expanded={open} aria-controls={panelId} onClick={() => setOpen((o) => !o)}>
          <ChevronRight className={cn("transition-transform", open && "rotate-90")} aria-hidden="true" />
          What was sent
        </Button>
        <span className="flex-1" />
        {actions.stop ? (
          <StopButton handoff={handoff} caps={agent?.adapter_capabilities} adapterType={agent?.adapter_type} onChanged={onChanged} />
        ) : null}
        <Button variant="ghost" size="sm" render={<Link href={`/handoffs/${handoff.public_id}`} />} nativeButton={false}>
          Open <ArrowUpRight aria-hidden="true" />
        </Button>
      </div>
      {open ? (
        <div id={panelId} className="border-t border-rule px-4 py-3">
          <SentDetails handoff={handoff} />
        </div>
      ) : null}
    </section>
  );
}
