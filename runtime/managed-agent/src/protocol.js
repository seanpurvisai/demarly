// Versioned command envelope shared by agentctl, the service and Demarly's provider
// (api/demarly/features/managed_agents/provider.py keeps the same rules).
//
// Request:  {"v": 1, "op": "<operation>", "payload": {...}}
// Response: {"v": 1, "ok": true, "result": {...}}
//           {"v": 1, "ok": false, "error": {"code": "...", "message": "...", "retryable": false}}

import { createHash } from "node:crypto";

export const PROTOCOL = 1;
import packageInfo from "../package.json" with { type: "json" };

export const RUNTIME_VERSION = packageInfo.version;
export const OPERATIONS = new Set(["health", "start_run", "read_run_events", "cancel_run", "drain"]);
export const MAX_INPUT_BYTES = 64 * 1024;
export const MAX_KEY_LENGTH = 200;
export const MAX_REQUEST_BYTES = 256 * 1024;
export const MAX_EVENTS_PER_PAGE = 100;
const ID_RE = /^[A-Za-z0-9][A-Za-z0-9._:\-]{0,199}$/;

export class RuntimeError extends Error {
  constructor(code, message = "", { retryable = false } = {}) {
    super(message || code);
    this.code = code;
    this.retryable = retryable;
  }
}

function requireId(payload, field) {
  const value = payload[field];
  if (typeof value !== "string" || !ID_RE.test(value)) {
    throw new RuntimeError("invalid_payload", `${field} must be a short identifier string`);
  }
  return value;
}

export function validateRequest(request) {
  if (request === null || typeof request !== "object" || Array.isArray(request)) {
    throw new RuntimeError("invalid_request", "request must be an object");
  }
  if (request.v !== PROTOCOL) {
    throw new RuntimeError("unsupported_protocol", `protocol ${PROTOCOL} required`);
  }
  const op = request.op;
  if (typeof op !== "string" || !OPERATIONS.has(op)) {
    throw new RuntimeError("unsupported_operation", "unknown operation");
  }
  const payload = request.payload ?? {};
  if (payload === null || typeof payload !== "object" || Array.isArray(payload)) {
    throw new RuntimeError("invalid_payload", "payload must be an object");
  }
  return { op, payload: validatePayload(op, payload) };
}

export function validatePayload(op, payload) {
  switch (op) {
    case "health":
    case "drain":
      return {};
    case "start_run": {
      if (typeof payload.input !== "string") throw new RuntimeError("invalid_payload", "input must be a string");
      if (Buffer.byteLength(payload.input, "utf8") > MAX_INPUT_BYTES) {
        throw new RuntimeError("invalid_payload", "input is too large");
      }
      const model = payload.model_id;
      if (typeof model !== "string" || !model || model.length > MAX_KEY_LENGTH) {
        throw new RuntimeError("invalid_payload", "model_id must be a non-empty string");
      }
      return {
        run_id: requireId(payload, "run_id"),
        session_id: requireId(payload, "session_id"),
        model_id: model,
        input: payload.input,
      };
    }
    case "read_run_events": {
      const after = payload.after_seq ?? 0;
      if (!Number.isSafeInteger(after) || after < 0) {
        throw new RuntimeError("invalid_payload", "after_seq must be a non-negative integer");
      }
      return { run_id: requireId(payload, "run_id"), after_seq: after };
    }
    case "cancel_run":
      return { run_id: requireId(payload, "run_id") };
    default:
      throw new RuntimeError("unsupported_operation", "unknown operation");
  }
}

// Same digest as provider.input_digest: sha256 of the JSON array [session, model, input]
// (Python json.dumps with default separators and ensure_ascii=True).
export function inputDigest(sessionId, modelId, input) {
  return createHash("sha256").update(pythonJsonArray([sessionId, modelId, input]), "utf8").digest("hex");
}

function pythonJsonString(value) {
  let out = '"';
  for (const ch of value) {
    const code = ch.codePointAt(0);
    if (ch === '"') out += '\\"';
    else if (ch === "\\") out += "\\\\";
    else if (ch === "\n") out += "\\n";
    else if (ch === "\r") out += "\\r";
    else if (ch === "\t") out += "\\t";
    else if (ch === "\b") out += "\\b";
    else if (ch === "\f") out += "\\f";
    else if (code < 0x20 || (code >= 0x7f && code <= 0xffff)) out += "\\u" + code.toString(16).padStart(4, "0");
    else if (code > 0xffff) {
      const v = code - 0x10000;
      out += "\\u" + (0xd800 + (v >> 10)).toString(16) + "\\u" + (0xdc00 + (v & 0x3ff)).toString(16);
    } else out += ch;
  }
  return out + '"';
}

function pythonJsonArray(values) {
  return "[" + values.map(pythonJsonString).join(", ") + "]";
}

export function ok(result) {
  return { v: PROTOCOL, ok: true, result };
}

export function fail(error) {
  const code = error instanceof RuntimeError ? error.code : "runtime_error";
  const message = error instanceof RuntimeError ? error.message : "internal error";
  return { v: PROTOCOL, ok: false, error: { code, message: String(message).slice(0, 300), retryable: Boolean(error?.retryable) } };
}
