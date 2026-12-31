// REST contract for the Desk: api/demarly/features/desk (threads, messages, SSE), the handoff
// routes for /needs-you, and the router package's /orchestrator routes. Keep in step with
// docs/build/API-orchestration.md.
import type { Approval } from "@/features/connectors/types";
import type { Handoff } from "@/features/handoffs/types";

export type MessageKind = "user" | "orchestrator" | "handoff" | "result" | "question" | "approval" | "choice" | "system";
export type AuthorType = "user" | "orchestrator" | "agent" | "system";

export interface Thread {
  id: string;
  title: string;
  archived_at: string | null;
  last_message_seq: number;
  last_message_at: string | null;
  created_by: string | null;
  created_at: string;
  updated_at: string;
  preview: string | null;
  open_handoffs: number;
  waiting_on_you: number;
}

export interface ChoiceCandidate {
  agent_id: string;
  name: string;
  title?: string | null;
  where?: string | null;
  score?: number | null;
  reason?: string | null;
}

export interface ReviewRequest {
  request_id: string;
  result_id: string;
  include_brief: boolean;
  agent_id: string;
  text: string;
}

export interface MessageData {
  review?: Omit<ReviewRequest, "text"> & {
    reviewer: string;
    source: { agent: string; handoff: string; truncated: boolean };
  };
  handoff_id?: string;
  /** The handoff as it was when the message was read; live changes come from `handoff` events. */
  handoff?: Handoff | null;
  citations?: string[];
  outcome?: string;
  summary?: string;
  error?: string | null;
  reply_to?: string;
  notice?: string;
  question_id?: string;
  question?: string;
  approval_id?: string;
  approval?: Approval | null;
  // choice messages
  candidates?: ChoiceCandidate[];
  offer_all_agents?: boolean;
  suggest_all_agents?: boolean;
  original_message_id?: string;
  brief?: string;
  /** Set once a candidate was chosen. The chosen agent and handoff sit beside it (`agent_id`, `handoff_id`) or inside it. */
  resolved?: unknown;
  agent_id?: string;
  [key: string]: unknown;
}

export interface Message {
  id: string;
  thread_id: string;
  seq: number;
  kind: MessageKind;
  author_type: AuthorType;
  author_id: string | null;
  body: string;
  data: MessageData;
  created_at: string;
}

/** A message in the transcript: stored, or sent by this browser and not yet confirmed. */
export interface Entry extends Omit<Message, "seq"> {
  seq: number | null;
  /** Set while the POST is in flight. */
  pending?: boolean;
  /** Set when the POST failed; the text stays so it can be sent again. */
  failed?: string;
}

export interface NeedsYouItem {
  key: string;
  kind: "approval" | "question" | "failure";
  title: string;
  detail: string;
  created_at: string | null;
  handoff_id: string | null;
  thread_id: string | null;
  agent_id: string | null;
  agent_name: string | null;
  approval: Approval | null;
  handoff: Handoff | null;
}

export interface NeedsYou {
  items: NeedsYouItem[];
  counts: { approval: number; question: number; failure: number; total: number };
  visible: number;
  hidden: number;
}

// ---- Router package: /orchestrator -------------------------------------------------------------

export type OrchestratorMode = "rules" | "model";

export interface OrchestratorSettings {
  mode: OrchestratorMode;
  model: { base_url: string; model: string; has_key: boolean } | null;
  confidence_threshold: number;
  source: "env" | "workspace" | "none";
}

export interface OrchestratorSettingsPatch {
  mode: OrchestratorMode;
  base_url?: string;
  model?: string;
  /** Write-only. `null` clears the stored key; leave it out to keep it. */
  api_key?: string | null;
  confidence_threshold?: number;
}

export interface RouteDecision {
  action: "delegate" | "answer" | "clarify";
  agent_id: string | null;
  agent_name: string | null;
  agent_ids?: string[];
  brief: string;
  confidence: number;
  reason: string;
  candidates: { agent_id: string; name: string; score: number | null }[];
  /** A clarify decision whose candidates are open handoffs a reply can be delivered to. */
  reply?: boolean;
}

export interface RouteTest {
  decision: RouteDecision;
  latency_ms: number;
  used_model: boolean;
}
