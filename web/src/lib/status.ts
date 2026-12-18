// Status vocabulary (SPEC §4) -> word, glyph and tone. Rendered by <StatusPill>.
// Status is always word + glyph; colour only reinforces it. Success is green + check, live work is
// the lime thread + moving dots, attention is ochre + triangle, failure is red + cross.
import {
  ArrowRight,
  Ban,
  Check,
  Circle,
  CircleDot,
  Clock,
  Ellipsis,
  Hourglass,
  Pause,
  Square,
  TriangleAlert,
  X,
  type LucideIcon,
} from "lucide-react";

export type StatusTone = "neutral" | "muted" | "attention" | "danger" | "active" | "success";

export type StatusMeta = { label: string; glyph: LucideIcon; tone: StatusTone; live?: boolean };

export const AGENT_STATUSES = ["ready", "working", "needs_you", "offline", "paused"] as const;
export const HANDOFF_STATES = [
  "queued",
  "sent",
  "accepted",
  "working",
  "needs_input",
  "done",
  "failed",
  "cancelled",
  "stop_requested",
  "expired",
] as const;
export const CONNECTOR_STATUSES = ["connected", "needs_sign_in", "error", "pending"] as const;
export const KNOWLEDGE_STATUSES = ["ready", "processing", "failed", "pending"] as const;

export type AgentStatus = (typeof AGENT_STATUSES)[number];
export type HandoffState = (typeof HANDOFF_STATES)[number];
export type ConnectorStatus = (typeof CONNECTOR_STATUSES)[number];
export type KnowledgeStatus = (typeof KNOWLEDGE_STATUSES)[number];
export type KnownStatus = AgentStatus | HandoffState | ConnectorStatus | KnowledgeStatus;

/** One table for every vocabulary: a word means the same thing wherever it appears. */
export const STATUS_META: Record<KnownStatus, StatusMeta> = {
  // agent
  ready: { label: "Ready", glyph: Check, tone: "success" },
  working: { label: "Working", glyph: Ellipsis, tone: "active", live: true },
  needs_you: { label: "Needs you", glyph: TriangleAlert, tone: "attention" },
  offline: { label: "Offline", glyph: Circle, tone: "muted" },
  paused: { label: "Paused", glyph: Pause, tone: "muted" },
  // handoff
  queued: { label: "Queued", glyph: Clock, tone: "muted" },
  sent: { label: "Sent", glyph: ArrowRight, tone: "neutral" },
  accepted: { label: "Accepted", glyph: CircleDot, tone: "neutral" },
  needs_input: { label: "Needs input", glyph: TriangleAlert, tone: "attention" },
  done: { label: "Done", glyph: Check, tone: "success" },
  failed: { label: "Failed", glyph: X, tone: "danger" },
  cancelled: { label: "Cancelled", glyph: Ban, tone: "muted" },
  stop_requested: { label: "Stopping", glyph: Square, tone: "muted", live: true },
  expired: { label: "Expired", glyph: Hourglass, tone: "muted" },
  // connector
  connected: { label: "Connected", glyph: Check, tone: "success" },
  needs_sign_in: { label: "Needs sign-in", glyph: TriangleAlert, tone: "attention" },
  error: { label: "Error", glyph: X, tone: "danger" },
  pending: { label: "Pending", glyph: Clock, tone: "muted" },
  // knowledge
  processing: { label: "Processing", glyph: Ellipsis, tone: "active", live: true },
};

/** "needs_sign_in" -> "Needs sign in". Sentence case. */
export function humaniseStatus(status: string): string {
  const words = status.replace(/[_-]+/g, " ").trim().toLowerCase();
  return words ? words[0].toUpperCase() + words.slice(1) : "Unknown";
}

export function isKnownStatus(status: string): status is KnownStatus {
  return Object.prototype.hasOwnProperty.call(STATUS_META, status);
}

/** Meta for any status string. Unknown values render as a muted hollow circle with their own words. */
export function getStatusMeta(status: string | null | undefined): StatusMeta {
  const key = (status ?? "").trim().toLowerCase();
  if (isKnownStatus(key)) return STATUS_META[key];
  return { label: humaniseStatus(key), glyph: Circle, tone: "muted" };
}

/** Tailwind text colour per tone. */
export const TONE_TEXT: Record<StatusTone, string> = {
  neutral: "text-foreground",
  active: "text-accent",
  success: "text-success",
  muted: "text-muted-foreground",
  attention: "text-attention",
  danger: "text-danger",
};

/** Soft tinted fill per tone (the pill background). Every TONE_TEXT colour is 4.5:1 or more on it. */
export const TONE_SOFT: Record<StatusTone, string> = {
  neutral: "bg-hover",
  active: "bg-accent-soft",
  success: "bg-success-soft",
  muted: "bg-hover",
  attention: "bg-attention-soft",
  danger: "bg-danger-soft",
};
