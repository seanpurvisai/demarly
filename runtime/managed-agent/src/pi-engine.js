// The Pi engine: one conversational turn per run through the Pi agent loop
// (@earendil-works/pi-agent-core 1.8.0) against OpenRouter (@earendil-works/pi-ai 1.8.0).
//
// Credential contract: the only secret read is OPENROUTER_API_KEY. It is taken from the environment
// once, removed from it, kept in this closure and handed to pi-ai per request through `getApiKey`.
// pi-ai's ambient auth sees an environment that holds nothing else, and no credential file is
// consulted. The key never appears in events, receipts, history, health or logs; provider error
// text is redacted before it is journaled.
//
// Model contract: fixed-list installs use bundled Pi metadata. In auto mode the control plane
// vets the ID against OpenRouter, and this guest forwards that exact ID to OpenRouter.
//
// Run contract: text deltas are coalesced into `assistant` events, the final text becomes the
// `result` event (with token usage), and failures end in one `failed` event "<code>: <detail>".
// An answer cut off by the output limit is still a `result`, opening with INCOMPLETE_NOTICE.
// Cancellation aborts the in-flight HTTP request. Completed turns extend the session history.
//
// Tests inject `streamFn` (a fake Pi stream) and `env`; production passes neither.

import { createHash } from "node:crypto";
import { DYNAMIC_MODELS, isRoutedModelId } from "./config.js";
import { SessionHistory } from "./history.js";
import { RuntimeError } from "./protocol.js";

export const SYSTEM_PROMPT =
  "You are an AI agent managed by Demarly, running in your own private machine. " +
  "Answer the request you are given directly and concisely. " +
  "You have no tools in this release: do not claim to have browsed, run code or changed files.";

// First, not last: consumers that shorten a result (reviews, thread recaps, routines) keep its start.
export const INCOMPLETE_NOTICE =
  "[Incomplete: the model reached its output limit, so this answer stops early. " +
  "Ask the agent to continue in the same thread, or ask for a shorter answer.]\n\n";

const KEY_RE = /^[\x21-\x7e]{8,512}$/;
const OPENROUTER_URL = "https://openrouter.ai/api/v1";

export function takeCredential(env) {
  const key = env.OPENROUTER_API_KEY;
  delete env.OPENROUTER_API_KEY; // nothing later in this process (or a child) can read it from env
  if (typeof key !== "string" || key.trim() === "") return { key: null, problem: "credential_missing" };
  const trimmed = key.trim();
  if (!KEY_RE.test(trimmed)) return { key: null, problem: "credential_invalid" };
  return { key: trimmed, problem: null };
}

export function redact(text, key) {
  let out = String(text ?? "");
  if (key) out = out.split(key).join("[redacted]");
  out = out
    .replace(/sk-or-[A-Za-z0-9_-]+/g, "[redacted]")
    .replace(/Bearer\s+\S+/gi, "Bearer [redacted]")
    .replace(/\s+/g, " ")
    .trim();
  return Array.from(out).slice(0, 200).join("");
}

export function classifyError(message) {
  const m = String(message ?? "").toLowerCase();
  // OpenRouter also answers 403 for a spent key limit and for moderated input, so check those first.
  if (/\b402\b|insufficient (credits|balance)|payment required|credit limit|key limit/.test(m)) return "model_credits_exhausted";
  if (/requires moderation|input was flagged|finish_reason: content_filter/.test(m)) return "model_content_refused";
  if (/\b(401|403)\b|unauthori[sz]ed|forbidden|invalid api key|no auth credentials|user not found/.test(m)) return "model_auth_failed";
  if (/\b429\b|rate.?limit|too many requests/.test(m)) return "model_rate_limited";
  if (/\b404\b|no endpoints found|model not found|not a valid model/.test(m)) return "model_not_found";
  if (/timed? ?out|timeout|etimedout|econnreset|socket hang up|\b(502|503|504)\b/.test(m)) return "model_timeout";
  return "model_error";
}

function textOf(message) {
  if (!message || !Array.isArray(message.content)) return "";
  return message.content.filter((c) => c?.type === "text" && typeof c.text === "string").map((c) => c.text).join("");
}

function usageOf(message, knownPrice) {
  const u = message?.usage;
  if (!u || typeof u !== "object") return undefined;
  const n = (v) => (Number.isFinite(v) && v >= 0 ? v : 0);
  const usage = { input: n(u.input), output: n(u.output), total_tokens: n(u.totalTokens) };
  if ((knownPrice || u.cost?.totalFromProvider === true) && Number.isFinite(u.cost?.total)) {
    usage.cost_usd = Math.round(u.cost.total * 1e6) / 1e6;
  }
  return usage;
}

/** Build a text model descriptor for an ID published after Pi's bundled catalogue. */
function openRouterChatModel(id, maxTokens) {
  return {
    id,
    name: id,
    api: "openai-completions",
    provider: "openrouter",
    baseUrl: OPENROUTER_URL,
    input: ["text"],
    reasoning: false,
    contextWindow: 0, // OpenRouter enforces the model's actual context limit.
    maxTokens,
    // Pi requires a cost object. Unknown prices are omitted from result usage unless OpenRouter reports a cost.
    cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
  };
}

function historyMessages(turns, model) {
  const messages = [];
  for (const t of turns) {
    messages.push({ role: "user", content: t.user, timestamp: t.at ?? 0 });
    messages.push({
      role: "assistant",
      content: [{ type: "text", text: t.assistant }],
      api: model.api,
      provider: model.provider,
      model: model.id,
      usage: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, totalTokens: 0, cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 } },
      stopReason: "stop",
      timestamp: t.at ?? 0,
    });
  }
  return messages;
}

async function loadPi() {
  const [core, ai, openrouter] = await Promise.all([
    import("@earendil-works/pi-agent-core"),
    import("@earendil-works/pi-ai"),
    import("@earendil-works/pi-ai/providers/openrouter"),
  ]);
  return { Agent: core.Agent, createModels: ai.createModels, openrouterProvider: openrouter.openrouterProvider };
}

export function piEngine({
  env = process.env,
  stateDir,
  models = [],
  streamFn: injectedStreamFn,
  runTimeoutMs = 300_000,
  maxOutputTokens = 4096,
  historyTurns = 20,
  historyBytes = 256 * 1024,
  flushMs = 500,
  flushChars = 400,
  now = () => Date.now(),
} = {}) {
  const dynamicModels = models === DYNAMIC_MODELS;
  const allowlist = dynamicModels ? [] : models;
  const { key, problem } = takeCredential(env);
  const history = new SessionHistory(stateDir, { maxTurns: historyTurns, maxBytes: historyBytes });
  let state = { ok: false, code: "engine_starting", message: "the Pi engine is starting" };
  let pi = null;
  let catalog = new Map();
  let streamFn = null;

  function acceptsModel(id) {
    return dynamicModels ? isRoutedModelId(id) : catalog.has(id);
  }

  return {
    name: "pi",
    ...(dynamicModels ? { modelMode: DYNAMIC_MODELS } : {}),

    async open() {
      try {
        pi = await loadPi();
      } catch {
        state = { ok: false, code: "engine_unavailable", message: "the Pi packages are not installed in this release" };
        return;
      }
      const provider = pi.openrouterProvider();
      const known = new Map(provider.getModels().map((m) => [m.id, m]));
      const missing = allowlist.filter((id) => !known.has(id));
      catalog = dynamicModels ? known : new Map(allowlist.filter((id) => known.has(id)).map((id) => [id, known.get(id)]));
      if (injectedStreamFn) {
        streamFn = injectedStreamFn;
      } else {
        // Ambient auth sees only the captured OpenRouter key; never other env vars or files.
        const registry = pi.createModels({
          authContext: {
            env: async (name) => (name === "OPENROUTER_API_KEY" && key ? key : undefined),
            fileExists: async () => false,
          },
        });
        registry.setProvider(provider);
        streamFn = (model, context, options) => registry.streamSimple(model, context, options);
      }
      if (!dynamicModels && (allowlist.length === 0 || missing.length > 0)) {
        state = { ok: false, code: "config_invalid", message: "a configured model is not in the OpenRouter catalog" };
      } else if (problem) {
        state = { ok: false, code: problem === "credential_missing" ? "credential_missing" : "config_invalid", message: "the model credential is missing or malformed" };
      } else {
        state = { ok: true };
      }
    },

    available: () => state,

    models: () => [...allowlist],

    accept({ model_id }) {
      if (!acceptsModel(model_id)) throw new RuntimeError("model_not_allowed", "model_id is not enabled on this agent");
    },

    async run({ run, signal, emit }) {
      if (!state.ok) throw new RuntimeError(state.code, state.message);
      if (!acceptsModel(run.model_id)) {
        await emit("failed", "model_not_allowed: model_id is not enabled on this agent");
        return;
      }
      const knownModel = catalog.get(run.model_id);
      const model = knownModel ?? openRouterChatModel(run.model_id, maxOutputTokens);

      await history.withSession(run.session_id, async () => {
        if (signal.aborted) return;
        const turns = await history.load(run.session_id);
        const agent = new pi.Agent({
          initialState: {
            systemPrompt: SYSTEM_PROMPT,
            model,
            thinkingLevel: model.reasoning ? "low" : "off",
            tools: [],
            messages: historyMessages(turns, model),
          },
          // Runs have no tools. An unexpected tool call must not start another model turn.
          finishTurn: () => ({ action: "end" }),
          // A lost response can still be billable. Only the owner may request another attempt.
          streamFn: (m, context, options) =>
            streamFn(m, context, { ...options, maxTokens: Math.min(maxOutputTokens, m.maxTokens || maxOutputTokens), timeoutMs: Math.min(runTimeoutMs, 120_000), maxRetries: 0 }),
          getApiKey: (providerId) => (providerId === "openrouter" && key ? key : undefined),
          // Provider cache affinity without exposing Demarly's session identifier.
          sessionId: createHash("sha256").update(`demarly:${run.session_id}`, "utf8").digest("hex").slice(0, 32),
          identity: { attribution: null },
        });

        let buffer = "";
        let lastFlush = now();
        let chain = Promise.resolve();
        const flush = () => {
          if (!buffer) return chain;
          const text = buffer;
          buffer = "";
          lastFlush = now();
          chain = chain.then(() => emit("assistant", text));
          return chain;
        };
        agent.subscribe(async (event) => {
          if (event.type !== "message_update") return;
          const e = event.assistantMessageEvent;
          if (e?.type !== "text_delta" || typeof e.delta !== "string") return;
          buffer += e.delta;
          if (buffer.length >= flushChars || now() - lastFlush >= flushMs) await flush();
        });

        let deadlineHit = false;
        const onAbort = () => agent.abort();
        signal.addEventListener("abort", onAbort, { once: true });
        const deadline = setTimeout(() => {
          deadlineHit = true;
          agent.abort();
        }, runTimeoutMs);
        deadline.unref?.();
        try {
          await agent.prompt(run.input);
          await agent.waitForIdle();
        } catch (error) {
          if (!signal.aborted) {
            await flush();
            await emit("failed", `${classifyError(error?.message)}: ${redact(error?.message, key) || "the model request failed"}`);
          }
          return;
        } finally {
          clearTimeout(deadline);
          signal.removeEventListener("abort", onAbort);
        }
        if (signal.aborted) return; // the service already recorded `cancelled`
        await flush();

        const final = [...agent.state.messages].reverse().find((m) => m?.role === "assistant");
        if (deadlineHit) {
          await emit("failed", `run_deadline_exceeded: no answer within ${Math.round(runTimeoutMs / 1000)}s`);
          return;
        }
        if (!final || final.stopReason === "error" || final.stopReason === "aborted") {
          const detail = final?.errorMessage ?? agent.state.errorMessage ?? "the model request failed";
          await emit("failed", `${classifyError(detail)}: ${redact(detail, key)}`);
          return;
        }
        const text = textOf(final);
        const cutOff = final.stopReason === "length";
        if (cutOff && !text.trim()) {
          await emit("failed", "model_output_limit: the model reached its output limit before writing an answer");
          return;
        }
        if (!text.trim()) {
          await emit("failed", "model_empty_reply: the model returned no text");
          return;
        }
        const recorded = await emit("result", cutOff ? INCOMPLETE_NOTICE + text : text, { usage: usageOf(final, Boolean(knownModel)) });
        if (recorded) {
          // The partial answer is remembered without the notice, so the agent can continue it.
          await history.append(run.session_id, { user: run.input, assistant: text, model: model.id, at: now() });
        }
      });
    },
  };
}
