export const SCHEMA = "demarly.bridge.v1";
export const MAX_FRAME = 256 * 1024;

export const UUID = /^[a-f\d]{8}(?:-[a-f\d]{4}){3}-[a-f\d]{12}$/i;
export type HarnessKind = "claude" | "codex";

export interface Job {
  type: "job";
  run_id: string;
  idempotency_key: string;
  harness: HarnessKind;
  job: { input: string; instructions: string; session_id?: string };
  mcp: { path: string; token: string };
}

export interface RunEvent {
  type: "event";
  run_id: string;
  seq: number;
  event: string;
  data: Record<string, unknown>;
}

type ServerFrame =
  | { type: "welcome"; heartbeat_seconds: number; lease_seconds: number }
  | { type: "heartbeat" }
  | { type: "ack"; run_id: string; seq: number }
  | { type: "stop" | "discard"; run_id: string }
  | { type: "clarify"; run_id: string; request_id: string; answer: string }
  | Job;

export function record(value: unknown): Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? value as Record<string, unknown>
    : {};
}

export function parseFrame(raw: string, link: string): ServerFrame {
  const value = record(JSON.parse(raw));
  if (value.schema !== SCHEMA) throw new Error("Unexpected bridge protocol.");
  if (value.type === "welcome" && value.heartbeat_seconds === 10 && value.lease_seconds === 90) {
    return { type: "welcome", heartbeat_seconds: 10, lease_seconds: 90 };
  }
  if (value.type === "heartbeat") return { type: "heartbeat" };
  const run_id = value.run_id;
  if (typeof run_id !== "string" || !UUID.test(run_id)) throw new Error("Invalid bridge run ID.");
  if (value.type === "stop" || value.type === "discard") return { type: value.type, run_id };
  if (value.type === "ack" && typeof value.seq === "number" && Number.isSafeInteger(value.seq)) {
    return { type: "ack", run_id, seq: value.seq };
  }
  if (value.type === "clarify" && typeof value.request_id === "string" && typeof value.answer === "string") {
    return { type: "clarify", run_id, request_id: value.request_id, answer: value.answer };
  }
  const job = record(value.job);
  const mcp = record(value.mcp);
  if (value.type === "job" && (value.harness === "claude" || value.harness === "codex")
      && typeof value.idempotency_key === "string" && typeof job.input === "string"
      && typeof job.instructions === "string" && (job.session_id === undefined || typeof job.session_id === "string")
      && mcp.path === `/mcp/l/${link}` && typeof mcp.token === "string" && /^dml_[\w-]+$/.test(mcp.token)) {
    return {
      type: "job", run_id, harness: value.harness, idempotency_key: value.idempotency_key,
      job: { input: job.input, instructions: job.instructions, session_id: job.session_id },
      mcp: { path: mcp.path, token: mcp.token },
    };
  }
  throw new Error("Invalid bridge frame.");
}
