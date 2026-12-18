// REST contract for handoffs: api/demarly/features/handoffs (`to_public`, `event_public`) and
// docs/build/API-orchestration.md. Keep these in step with them.

export type HandoffState =
  | "queued"
  | "sent"
  | "accepted"
  | "working"
  | "needs_input"
  | "done"
  | "failed"
  | "cancelled"
  | "stop_requested"
  | "expired";

export type CostStatus = "reported" | "estimated" | "unknown";

export interface HandoffQuestion {
  id: string;
  text: string;
  asked_at: string | null;
  answer: string | null;
  answered_at: string | null;
}

export interface HandoffResult {
  summary?: string;
  text?: string;
  citations?: string[];
  [key: string]: unknown;
}

export interface Handoff {
  id: string;
  public_id: string;
  number: number | null;
  display_id: string;
  thread_id: string | null;
  agent_id: string | null;
  agent_name: string | null;
  link_id: string | null;
  title: string;
  brief: string;
  /** Knowledge citation ids that went with the brief. */
  citations: string[];
  /** Present when the API sends the packed context along with the handoff. */
  context?: Record<string, unknown> | null;
  state: HandoffState;
  state_version: number;
  open: boolean;
  status_note: string | null;
  progress: { text: string; at: string | null } | null;
  question: HandoffQuestion | null;
  follow_up_count: number;
  pending_follow_ups: number;
  result: HandoffResult | null;
  error: string | null;
  usage: Record<string, unknown> | null;
  cost_usd: number | null;
  cost_status: CostStatus | null;
  wake: "delivered" | "rejected" | "unknown" | "none" | null;
  lease_expires_at: string | null;
  sent_at: string | null;
  accepted_at: string | null;
  finished_at: string | null;
  stop_requested_at: string | null;
  acknowledged_at: string | null;
  created_by_type: string;
  created_by_id: string | null;
  last_event_seq: number;
  created_at: string;
  updated_at: string;
}

export type HandoffEventKind =
  | "assistant"
  | "thinking"
  | "tool_call"
  | "tool_result"
  | "result"
  | "system"
  | "stderr"
  | "state"
  | "question"
  | "answer"
  | "follow_up"
  | "usage"
  | "note"
  | "approval";

export interface HandoffEvent {
  id: string;
  handoff_id: string;
  seq: number;
  kind: HandoffEventKind | (string & {});
  data: Record<string, unknown>;
  created_at: string;
}

export interface HandoffListQuery {
  /** One state, several separated by commas, or `open` / `closed`. */
  state?: string;
  agent_id?: string;
  thread_id?: string;
  limit?: number;
}
