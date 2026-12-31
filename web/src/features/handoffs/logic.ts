// Pure helpers for handoffs: which states are open, what the user may do in each, how long it has
// been running and how cost is worded. No React here, so it is all unit-testable.
import type { AdapterType } from "@/features/agents/types";
import { formatDuration, formatUsd } from "@/lib/format";

import type { Handoff, HandoffEvent, HandoffState } from "./types";

export const OPEN_STATES: readonly HandoffState[] = ["queued", "sent", "accepted", "working", "needs_input", "stop_requested"];
export const TERMINAL_STATES: readonly HandoffState[] = ["done", "failed", "cancelled", "expired"];
/** States in which the agent holds the work, so a handoff on the map is "in flight". */
export const IN_FLIGHT_STATES: readonly HandoffState[] = ["sent", "accepted", "working", "needs_input", "stop_requested"];

export const STOP_NOTE = "Stop requested. The agent may still be working in its own app.";

export const STOP_UNCONFIRMED_LABEL = "Stop unconfirmed";

/**
 * What happened when the run ended without confirming a stop, else null. The API records `error` for
 * a requested stop only once the run is over, and keeps it as the note when the handoff later closes.
 * A pending or confirmed stop has no such pair.
 */
export function settledStopOutcome(handoff: Pick<Handoff, "state" | "error" | "status_note">): string | null {
  const { state, error, status_note } = handoff;
  if (!error) return null;
  return state === "stop_requested" || (state === "cancelled" && status_note === error) ? error : null;
}

/** The toast after asking to stop: only a confirmed stop says "stopped". */
export function stopResultMessage(handoff: Pick<Handoff, "state" | "error" | "status_note" | "display_id">): string {
  const outcome = settledStopOutcome(handoff);
  if (outcome) return outcome;
  const { state, display_id: id } = handoff;
  if (state === "stop_requested") return STOP_NOTE;
  // A stale dialog can receive a handoff that closed when its acknowledgement window expired.
  if (state === "cancelled" && handoff.status_note) return handoff.status_note;
  if (state === "done") return `${id} had already finished`;
  if (state === "failed") return `${id} had already failed`;
  if (state === "expired") return `${id} had already expired`;
  return `${id} stopped`;
}

export function isOpen(state: string): boolean {
  return (OPEN_STATES as readonly string[]).includes(state);
}

export function isTerminal(state: string): boolean {
  return (TERMINAL_STATES as readonly string[]).includes(state);
}

export function isInFlight(state: string): boolean {
  return (IN_FLIGHT_STATES as readonly string[]).includes(state);
}

/** The slice of an agent's adapter capabilities the actions depend on. */
export interface StopCapability {
  can_cancel: boolean;
}

export interface HandoffActions {
  /** Show a Stop button. */
  stop: boolean;
  /** Stopping only asks: the agent may carry on in its own app. */
  stopIsBestEffort: boolean;
  /** Show the "Stop requested" sentence. */
  showStopNote: boolean;
  /** An unanswered question is waiting for the user. */
  answer: boolean;
  /** The user can send a follow-up message to the agent. */
  followUp: boolean;
  /** A failed or expired handoff can be dismissed from Needs you. */
  acknowledge: boolean;
}

/**
 * What the user can do with a handoff in its current state. `caps` is the agent's adapter
 * capabilities (null when unknown): without `can_cancel`, Stop is a request, never a guarantee.
 */
export function allowedActions(handoff: Pick<Handoff, "state" | "question" | "acknowledged_at">, caps?: StopCapability | null): HandoffActions {
  const { state } = handoff;
  const open = isOpen(state);
  const stopping = state === "stop_requested";
  return {
    stop: open && !stopping,
    stopIsBestEffort: stopping || caps?.can_cancel !== true,
    showStopNote: stopping,
    answer: state === "needs_input" && !!handoff.question && handoff.question.answer == null,
    followUp: open && !stopping,
    acknowledge: (state === "failed" || state === "expired") && handoff.acknowledged_at == null,
  };
}

export function canWithdrawFromInbox(handoff: Pick<Handoff, "state" | "accepted_at">, adapterType?: AdapterType): boolean {
  return adapterType === "mailbox" && handoff.accepted_at === null && (handoff.state === "queued" || handoff.state === "sent");
}

/** When the clock starts: the moment it was sent, else when it was created. */
export function startedAt(handoff: Pick<Handoff, "sent_at" | "created_at">): string {
  return handoff.sent_at ?? handoff.created_at;
}

/** Milliseconds the handoff has run (stops at `finished_at`). Never negative. */
export function elapsedMs(handoff: Pick<Handoff, "sent_at" | "created_at" | "finished_at" | "state">, now: number): number {
  const start = new Date(startedAt(handoff)).getTime();
  const end = handoff.finished_at ? new Date(handoff.finished_at).getTime() : isTerminal(handoff.state) ? start : now;
  if (!Number.isFinite(start) || !Number.isFinite(end)) return 0;
  return Math.max(0, end - start);
}

/** "3 min 05 s", or "" when there is nothing to show. */
export function elapsedLabel(handoff: Pick<Handoff, "sent_at" | "created_at" | "finished_at" | "state">, now: number): string {
  return formatDuration(Math.floor(elapsedMs(handoff, now) / 1000) * 1000);
}

/** Cost in words. Missing cost is never shown as zero. */
export function costLabel(handoff: Pick<Handoff, "cost_usd" | "cost_status">): string {
  const { cost_usd: cost, cost_status: status } = handoff;
  if (cost == null || !Number.isFinite(cost) || status == null || status === "unknown") return "cost not reported";
  if (status === "estimated") return `about ${formatUsd(cost)} (estimated)`;
  return `${formatUsd(cost)} (reported)`;
}

/** Add or replace events by `seq`, oldest first. Same seq twice keeps the newest copy. */
export function mergeEvents(current: readonly HandoffEvent[], incoming: readonly HandoffEvent[]): HandoffEvent[] {
  const bySeq = new Map<number, HandoffEvent>();
  for (const e of current) bySeq.set(e.seq, e);
  for (const e of incoming) bySeq.set(e.seq, e);
  return [...bySeq.values()].sort((a, b) => a.seq - b.seq);
}

/** The text of a result, whichever key the agent used. */
export function resultText(handoff: Pick<Handoff, "result">): string {
  const r = handoff.result;
  if (!r) return "";
  const text = typeof r.summary === "string" && r.summary ? r.summary : typeof r.text === "string" ? r.text : "";
  return text;
}

export function resultCitations(handoff: Pick<Handoff, "result">): string[] {
  const c = handoff.result?.citations;
  return Array.isArray(c) ? c.map(String) : [];
}
