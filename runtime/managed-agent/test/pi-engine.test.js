// Pi engine tests with an injected fake Pi stream: the real Pi agent loop and the real OpenRouter
// catalog from @earendil-works/pi-ai run, but no network request is made and no key is real.

import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync } from "node:fs";
import path from "node:path";
import { after, test } from "node:test";
import { fileURLToPath } from "node:url";
import { setTimeout as sleep } from "node:timers/promises";

import { createAssistantMessageEventStream } from "@earendil-works/pi-ai";
import { openrouterProvider } from "@earendil-works/pi-ai/providers/openrouter";
import { loadConfig, parseModels } from "../src/config.js";
import { createEngine } from "../src/engines.js";
import { INCOMPLETE_NOTICE, classifyError, redact, takeCredential } from "../src/pi-engine.js";
import { RuntimeService } from "../src/service.js";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const TMP_ROOT = path.join(ROOT, ".test-tmp");
const dirs = [];
function tempDir() {
  mkdirSync(TMP_ROOT, { recursive: true });
  const dir = mkdtempSync(path.join(TMP_ROOT, "pi-"));
  dirs.push(dir);
  return dir;
}
after(() => {
  for (const dir of dirs) rmSync(dir, { recursive: true, force: true });
});

const FAKE_KEY = "sk-or-v1-fixture0000000000000000000000000000";
const MODEL = "openai/gpt-oss-20b";
const START = { run_id: "run-1", session_id: "sess-1", model_id: MODEL, input: "Say hello" };

function message(model, text, extra = {}) {
  return {
    role: "assistant",
    content: text === null ? [] : [{ type: "text", text }],
    api: model.api,
    provider: model.provider,
    model: model.id,
    usage: { input: 12, output: 5, cacheRead: 0, cacheWrite: 0, totalTokens: 17, cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0.000123 } },
    stopReason: "stop",
    timestamp: Date.now(),
    ...extra,
  };
}

// A fake Pi stream. `script(model, context, options, stream)` drives it; every call is recorded.
function fakeStream(script) {
  const calls = [];
  const fn = (model, context, options) => {
    calls.push({ model, context, options });
    const stream = createAssistantMessageEventStream();
    queueMicrotask(() => script(model, context, options, stream).catch((e) => stream.push({ type: "error", reason: "error", error: message(model, null, { stopReason: "error", errorMessage: String(e) }) })));
    return stream;
  };
  fn.calls = calls;
  return fn;
}

const replyWith = (parts, { delayMs = 0, stopReason = "stop" } = {}) =>
  fakeStream(async (model, _context, options, stream) => {
    const partial = message(model, "");
    stream.push({ type: "start", partial });
    stream.push({ type: "text_start", contentIndex: 0, partial });
    for (const delta of parts) {
      if (delayMs) await sleep(delayMs);
      if (options.signal?.aborted) {
        stream.push({ type: "error", reason: "aborted", error: message(model, partial.content[0].text, { stopReason: "aborted", errorMessage: "Request was aborted" }) });
        return;
      }
      partial.content[0].text += delta;
      stream.push({ type: "text_delta", contentIndex: 0, delta, partial });
    }
    const final = message(model, parts.join(""), { stopReason });
    stream.push({ type: "text_end", contentIndex: 0, content: parts.join(""), partial: final });
    stream.push({ type: "done", reason: stopReason, message: final });
  });

async function piService(streamFn, { env = { OPENROUTER_API_KEY: FAKE_KEY }, stateDir = tempDir(), ...rest } = {}) {
  const engine = createEngine("pi", { env, stateDir, models: [MODEL, "anthropic/claude-haiku-4.5"], streamFn, flushMs: 0, ...rest });
  return new RuntimeService({ stateDir, engine, agentId: "3f8a2c1e-9b7d-4e6f-a5c4-1d2e3f4a5b6c" }).open();
}

async function waitFor(svc, runId, states) {
  for (let i = 0; i < 400; i++) {
    const page = svc.readRunEvents({ run_id: runId, after_seq: 0 });
    if (states.includes(page.state)) return page;
    await sleep(5);
  }
  throw new Error(`run never reached ${states}`);
}

function allFiles(dir) {
  return readdirSync(dir, { recursive: true, withFileTypes: true })
    .filter((e) => e.isFile())
    .map((e) => readFileSync(path.join(e.parentPath ?? e.path, e.name), "utf8"))
    .join("\n");
}

test("streams deltas, ends with result and usage, passes key and limits only through the request", async () => {
  const env = { OPENROUTER_API_KEY: FAKE_KEY, OTHER: "x" };
  const stream = replyWith(["Hel", "lo ", "team"]);
  const svc = await piService(stream, { env, maxOutputTokens: 512 });
  assert.equal(env.OPENROUTER_API_KEY, undefined, "the key is removed from the environment");
  const health = svc.health();
  assert.equal(health.ready, true);
  assert.equal(health.engine, "pi");
  assert.deepEqual(health.models, [MODEL, "anthropic/claude-haiku-4.5"]);
  assert.ok(!JSON.stringify(health).includes(FAKE_KEY));

  await svc.handle("start_run", START);
  const page = await waitFor(svc, "run-1", ["done", "failed"]);
  assert.equal(page.state, "done");
  const assistant = page.events.filter((e) => e.kind === "assistant").map((e) => e.text).join("");
  assert.equal(assistant, "Hello team");
  const result = page.events.at(-1);
  assert.equal(result.kind, "result");
  assert.equal(result.text, "Hello team");
  assert.deepEqual(result.usage, { input: 12, output: 5, total_tokens: 17, cost_usd: 0.000123 });

  const call = stream.calls[0];
  assert.equal(call.model.id, MODEL);
  assert.equal(call.model.provider, "openrouter");
  assert.equal(call.options.apiKey, FAKE_KEY);
  assert.equal(call.options.maxTokens, 512);
  assert.equal(call.options.reasoning, "low");
  assert.ok(call.options.signal instanceof AbortSignal);
  assert.notEqual(call.options.sessionId, "sess-1", "Demarly's session ID is not sent to the provider");
  const user = call.context.messages.filter((m) => m.role === "user");
  assert.equal(user.at(-1).content.at?.(0)?.text ?? user.at(-1).content, "Say hello");

  assert.ok(!allFiles(svc.journal.root.replace(/runs$/, "")).includes(FAKE_KEY), "the key is never written to state");
  await svc.close();
});

test("session history replays completed turns, is per session and bounded", async () => {
  const stateDir = tempDir();
  const stream = replyWith(["ok"]);
  const svc = await piService(stream, { stateDir, historyTurns: 2 });
  for (let i = 1; i <= 3; i++) {
    await svc.handle("start_run", { ...START, run_id: `r${i}`, input: `turn ${i}` });
    await waitFor(svc, `r${i}`, ["done"]);
  }
  await svc.handle("start_run", { ...START, run_id: "other", session_id: "sess-2", input: "fresh" });
  await waitFor(svc, "other", ["done"]);

  const texts = (call) => call.context.messages.filter((m) => m.role === "user").map((m) => (typeof m.content === "string" ? m.content : m.content.map((c) => c.text).join("")));
  assert.deepEqual(texts(stream.calls[0]), ["turn 1"]);
  assert.deepEqual(texts(stream.calls[1]), ["turn 1", "turn 2"]);
  assert.deepEqual(texts(stream.calls[2]), ["turn 1", "turn 2", "turn 3"]);
  assert.deepEqual(texts(stream.calls[3]), ["fresh"], "sessions do not share history");
  await svc.close();

  // History survives a restart, bounded to the last two turns; a model switch still replays it.
  const stream2 = replyWith(["later"]);
  const again = await piService(stream2, { stateDir, historyTurns: 2 });
  await again.handle("start_run", { ...START, run_id: "r4", model_id: "anthropic/claude-haiku-4.5", input: "turn 4" });
  await waitFor(again, "r4", ["done"]);
  assert.deepEqual(texts(stream2.calls[0]), ["turn 2", "turn 3", "turn 4"]);
  assert.equal(stream2.calls[0].model.api, "anthropic-messages");
  await again.close();
});

test("provider failure ends failed with a classified, redacted message and no history", async () => {
  const stream = fakeStream(async (model, _c, _o, s) => {
    s.push({ type: "error", reason: "error", error: message(model, null, { stopReason: "error", errorMessage: `401 Unauthorized: key ${FAKE_KEY} rejected (Bearer ${FAKE_KEY})` }) });
  });
  const stateDir = tempDir();
  const svc = await piService(stream, { stateDir });
  await svc.handle("start_run", START);
  const page = await waitFor(svc, "run-1", ["failed", "done"]);
  assert.equal(page.state, "failed");
  const failed = page.events.at(-1);
  assert.match(failed.text, /^model_auth_failed: /);
  assert.ok(!failed.text.includes(FAKE_KEY));
  assert.ok(!failed.text.includes("fixture"));
  assert.ok(!allFiles(stateDir).includes(FAKE_KEY));

  // The failed turn is not remembered.
  const ok = replyWith(["fine"]);
  const svc2 = await piService(ok, { stateDir });
  await svc2.handle("start_run", { ...START, run_id: "run-2", input: "again" });
  await waitFor(svc2, "run-2", ["done"]);
  assert.equal(ok.calls[0].context.messages.filter((m) => m.role === "user").length, 1);
  await svc.close();
  await svc2.close();
});

test("a stream function that throws ends failed instead of hanging", async () => {
  const svc = await piService(() => {
    throw new Error("connect ETIMEDOUT");
  });
  await svc.handle("start_run", START);
  const page = await waitFor(svc, "run-1", ["failed", "done"]);
  assert.equal(page.state, "failed");
  assert.match(page.events.at(-1).text, /^model_timeout: /);
  await svc.close();
});

test("empty reply fails cleanly", async () => {
  const svc = await piService(replyWith([]));
  await svc.handle("start_run", START);
  const page = await waitFor(svc, "run-1", ["failed", "done"]);
  assert.equal(page.events.at(-1).text, "model_empty_reply: the model returned no text");
  await svc.close();
});

test("an answer cut off by the output limit keeps its text and usage but is marked incomplete", async () => {
  const stateDir = tempDir();
  const svc = await piService(replyWith(["First ", "half"], { stopReason: "length" }), { stateDir });
  await svc.handle("start_run", START);
  const page = await waitFor(svc, "run-1", ["failed", "done"]);
  assert.equal(page.state, "done");
  const result = page.events.at(-1);
  assert.equal(result.text, `${INCOMPLETE_NOTICE}First half`);
  assert.deepEqual(result.usage, { input: 12, output: 5, total_tokens: 17, cost_usd: 0.000123 });
  assert.equal(page.events.filter((e) => e.kind === "assistant").map((e) => e.text).join(""), "First half");
  await svc.close();

  // The next turn sees the partial answer itself, so "continue" works; the notice is not replayed.
  const next = replyWith(["second half"]);
  const again = await piService(next, { stateDir });
  await again.handle("start_run", { ...START, run_id: "run-2", input: "continue" });
  const done = await waitFor(again, "run-2", ["done", "failed"]);
  assert.equal(done.events.at(-1).text, "second half");
  assert.equal(next.calls.length, 1);
  assert.deepEqual(next.calls[0].context.messages.filter((m) => m.role === "assistant").map((m) => m.content[0].text), ["First half"]);
  await again.close();
});

test("an output limit reached before any answer fails and is not retried", async () => {
  const stream = replyWith([], { stopReason: "length" });
  const svc = await piService(stream);
  await svc.handle("start_run", START);
  const page = await waitFor(svc, "run-1", ["failed", "done"]);
  assert.equal(page.state, "failed");
  assert.match(page.events.at(-1).text, /^model_output_limit: /);
  assert.equal(stream.calls.length, 1);
  await svc.close();
});

test("an uncertain provider outcome never sends a second model request", async (t) => {
  let requests = 0;
  t.mock.method(globalThis, "fetch", async () => {
    requests++;
    throw new TypeError("connection lost after submitting the request");
  });
  const svc = await piService(undefined);
  try {
    await svc.handle("start_run", START);
    const page = await waitFor(svc, START.run_id, ["done", "failed"]);
    assert.equal(page.state, "failed");
    assert.equal(requests, 1);
  } finally {
    await svc.close();
  }
});

test("a truncated tool call cannot trigger a second turn in a text-only run", async (t) => {
  let requests = 0;
  t.mock.method(globalThis, "fetch", async () => {
    requests++;
    const tool = { index: 0, id: "call_1", type: "function", function: { name: "unexpected", arguments: "{" } };
    const delta = requests === 1 ? { content: "Partial", tool_calls: [tool] } : { content: "Replaced" };
    const choices = [{ index: 0, delta: { role: "assistant", ...delta }, finish_reason: requests === 1 ? "length" : "stop" }];
    const chunk = { id: "c", object: "chat.completion.chunk", created: 1, model: MODEL, choices };
    return new Response(`data: ${JSON.stringify(chunk)}\n\ndata: [DONE]\n\n`, { headers: { "content-type": "text/event-stream" } });
  });
  const svc = await piService(undefined);
  try {
    await svc.handle("start_run", START);
    const page = await waitFor(svc, START.run_id, ["done", "failed"]);
    assert.equal(requests, 1);
    assert.equal(page.events.at(-1).text, INCOMPLETE_NOTICE + "Partial");
  } finally {
    await svc.close();
  }
});

test("cut-off and refused OpenRouter replies are recognised on the wire", async (t) => {
  const replies = [
    () => {
      const chunk = { id: "c", object: "chat.completion.chunk", created: 1, model: MODEL };
      const data = [
        { ...chunk, choices: [{ index: 0, delta: { role: "assistant", content: "Partial" }, finish_reason: "length" }] },
        { ...chunk, choices: [], usage: { prompt_tokens: 4, completion_tokens: 3, total_tokens: 7, cost: 0.000123 } },
      ];
      return new Response(`${data.map((d) => `data: ${JSON.stringify(d)}\n\n`).join("")}data: [DONE]\n\n`, { headers: { "content-type": "text/event-stream" } });
    },
    ...[[401, "User not found."], [402, "Insufficient credits"], [403, "Key limit exceeded (total limit)"]].map(
      ([code, text]) => () => Response.json({ error: { message: text, code } }, { status: code }),
    ),
  ];
  let requests = 0;
  t.mock.method(globalThis, "fetch", async () => replies[requests++]());
  const svc = await piService(undefined);
  try {
    const last = [];
    for (let i = 0; i < replies.length; i++) {
      await svc.handle("start_run", { ...START, run_id: `wire-${i}`, session_id: `wire-${i}` });
      last.push((await waitFor(svc, `wire-${i}`, ["done", "failed"])).events.at(-1));
    }
    assert.equal(last[0].text, `${INCOMPLETE_NOTICE}Partial`);
    assert.equal(last[0].usage.output, 3);
    assert.deepEqual(last.slice(1).map((e) => [e.kind, e.text.split(":")[0]]), [
      ["failed", "model_auth_failed"],
      ["failed", "model_credits_exhausted"],
      ["failed", "model_credits_exhausted"],
    ]);
    assert.equal(requests, replies.length, "a refused request is sent once");
  } finally {
    await svc.close();
  }
});

test("cancel aborts the in-flight request; nothing is recorded after cancelled", async () => {
  const stream = replyWith(["a", "b", "c", "d", "e", "f", "g", "h"], { delayMs: 40 });
  const stateDir = tempDir();
  const svc = await piService(stream, { stateDir });
  await svc.handle("start_run", START);
  await sleep(70);
  assert.deepEqual(await svc.handle("cancel_run", { run_id: "run-1" }), { confirmed: true });
  await svc.runs.get("run-1").done;
  assert.equal(stream.calls[0].options.signal.aborted, true);
  const page = svc.readRunEvents({ run_id: "run-1", after_seq: 0 });
  assert.equal(page.state, "cancelled");
  assert.equal(page.events.at(-1).kind, "cancelled");
  assert.equal(page.events.filter((e) => e.kind === "cancelled").length, 1);
  await sleep(100);
  assert.equal(svc.readRunEvents({ run_id: "run-1", after_seq: 0 }).events.length, page.events.length);

  // A cancelled turn is not remembered.
  const next = replyWith(["x"]);
  const svc2 = await piService(next, { stateDir });
  await svc2.handle("start_run", { ...START, run_id: "run-2" });
  await waitFor(svc2, "run-2", ["done"]);
  assert.equal(next.calls[0].context.messages.filter((m) => m.role === "user").length, 1);
  await svc.close();
  await svc2.close();
});

test("deadline aborts a stalled request and fails the run", async () => {
  const stream = fakeStream(
    (model, _c, options, s) =>
      new Promise((resolve) => {
        s.push({ type: "start", partial: message(model, "") });
        options.signal.addEventListener("abort", () => {
          s.push({ type: "error", reason: "aborted", error: message(model, null, { stopReason: "aborted", errorMessage: "Request was aborted" }) });
          resolve();
        });
      }),
  );
  const svc = await piService(stream, { runTimeoutMs: 60 });
  await svc.handle("start_run", START);
  const page = await waitFor(svc, "run-1", ["failed", "done"]);
  assert.equal(page.state, "failed");
  assert.match(page.events.at(-1).text, /^run_deadline_exceeded: /);
  await svc.close();
});

test("only allowlisted catalog models are accepted, before anything is recorded", async () => {
  const svc = await piService(replyWith(["x"]));
  await assert.rejects(svc.handle("start_run", { ...START, model_id: "openai/gpt-4o-mini" }), (e) => e.code === "model_not_allowed" && !e.retryable);
  assert.equal(svc.readRunEvents({ run_id: "run-1", after_seq: 0 }).found, false);
  await svc.close();

  // The production path (no injected stream) wires the real OpenRouter registry without a request.
  const real = createEngine("pi", { env: { OPENROUTER_API_KEY: FAKE_KEY }, stateDir: tempDir(), models: [MODEL] });
  const realSvc = await new RuntimeService({ stateDir: tempDir(), engine: real }).open();
  assert.equal(realSvc.health().ready, true);

  const unknown = createEngine("pi", { env: { OPENROUTER_API_KEY: FAKE_KEY }, stateDir: tempDir(), models: ["vendor/not-a-real-model"], streamFn: replyWith(["x"]) });
  const bad = await new RuntimeService({ stateDir: tempDir(), engine: unknown }).open();
  assert.equal(bad.health().reason, "config_invalid");
});

test("auto mode sends an unbundled text model to OpenRouter through Pi", async (t) => {
  const modelId = "fixture-provider/new-chat:free";
  assert.ok(!openrouterProvider().getModels().some((model) => model.id === modelId));
  const requests = [];
  t.mock.method(globalThis, "fetch", async (url, request) => {
    const body = JSON.parse(request.body);
    requests.push({
      url: String(url),
      model: body.model,
      stream: body.stream,
      maxTokens: body.max_tokens ?? body.max_completion_tokens,
      authenticated: new Headers(request.headers).get("authorization") === `Bearer ${FAKE_KEY}`,
    });
    const chunk = { id: "test-completion", object: "chat.completion.chunk", created: 1, model: modelId };
    const choices = [{ index: 0, delta: { role: "assistant", content: "Live model contract" }, finish_reason: "stop" }];
    const usage = { prompt_tokens: 4, completion_tokens: 3, total_tokens: 7 };
    if (requests.length === 2) Object.assign(usage, { cost: 0.000123, is_byok: false });
    const data = [{ ...chunk, choices }, { ...chunk, choices: [], usage }, "[DONE]"];
    return new Response(data.map((value) => `data: ${typeof value === "string" ? value : JSON.stringify(value)}\n\n`).join(""), {
      headers: { "content-type": "text/event-stream" },
    });
  });
  const svc = await piService(undefined, { models: "auto", maxOutputTokens: 512 });
  try {
    assert.equal(svc.health().ready, true);
    assert.equal(svc.health().model_mode, "auto");
    assert.deepEqual(svc.health().models, []);
    await assert.rejects(svc.handle("start_run", { ...START, model_id: "vendor/model:batch" }), { code: "model_not_allowed" });
    await assert.rejects(svc.handle("start_run", { ...START, model_id: `${modelId}\n` }), { code: "model_not_allowed" });
    assert.equal(svc.readRunEvents({ run_id: START.run_id, after_seq: 0 }).found, false);

    await svc.handle("start_run", { ...START, model_id: modelId });
    const first = await waitFor(svc, START.run_id, ["done", "failed"]);
    assert.equal(first.state, "done", first.events.at(-1).text);
    assert.equal(first.events.at(-1).text, "Live model contract");
    assert.deepEqual(first.events.at(-1).usage, { input: 4, output: 3, total_tokens: 7 });

    await svc.handle("start_run", { ...START, model_id: modelId, run_id: "run-2" });
    const second = await waitFor(svc, "run-2", ["done", "failed"]);
    assert.deepEqual(second.events.at(-1).usage, { input: 4, output: 3, total_tokens: 7, cost_usd: 0.000123 });
    assert.deepEqual(requests, Array(2).fill({
      url: "https://openrouter.ai/api/v1/chat/completions", model: modelId, stream: true, maxTokens: 512, authenticated: true,
    }));
  } finally {
    await svc.close();
  }
});

test("config parsing: model grammar, agent id, credential handling", () => {
  const errors = [];
  assert.deepEqual(parseModels(" openai/gpt-oss-20b , x-ai/grok-4.3,openai/gpt-oss-20b", errors), ["openai/gpt-oss-20b", "x-ai/grok-4.3"]);
  assert.deepEqual(errors, []);
  for (const bad of ["gpt-4", "OpenAI/GPT", "openai/gpt-oss-20b:batch", "a/b c", "../x/y", "auto,openai/gpt-oss-20b"]) {
    const e = [];
    parseModels(bad, e);
    assert.ok(e.length > 0, bad);
  }
  assert.deepEqual(parseModels(undefined), ["openai/gpt-oss-20b"]);
  assert.equal(loadConfig({ DEMARLY_AGENT_ENGINE: "pi", DEMARLY_AGENT_MODELS: "auto" }).models, "auto");

  const cfg = loadConfig({ DEMARLY_AGENT_ENGINE: "pi", DEMARLY_AGENT_ID: "3F8A2C1E-9B7D-4E6F-A5C4-1D2E3F4A5B6C" });
  assert.equal(cfg.agentId, "3f8a2c1e-9b7d-4e6f-a5c4-1d2e3f4a5b6c");
  assert.deepEqual(cfg.errors, []);
  const badCfg = loadConfig({ DEMARLY_AGENT_ID: "not-a-uuid", DEMARLY_AGENT_RUN_TIMEOUT_MS: "1" });
  assert.equal(badCfg.agentId, null);
  assert.equal(badCfg.errors.length, 2);
  assert.ok(!JSON.stringify(loadConfig({ OPENROUTER_API_KEY: FAKE_KEY })).includes(FAKE_KEY));

  assert.deepEqual(takeCredential({}), { key: null, problem: "credential_missing" });
  assert.deepEqual(takeCredential({ OPENROUTER_API_KEY: "has space inside" }), { key: null, problem: "credential_invalid" });
  assert.equal(redact(`x ${FAKE_KEY} y`, FAKE_KEY), "x [redacted] y");
  assert.equal(classifyError("429 Too Many Requests"), "model_rate_limited");
  assert.equal(classifyError("402 Payment Required"), "model_credits_exhausted");
  assert.equal(classifyError("403 Key limit exceeded (total limit)"), "model_credits_exhausted");
  assert.equal(classifyError("403 Your chosen model requires moderation and your input was flagged"), "model_content_refused");
  assert.equal(classifyError("403 Forbidden"), "model_auth_failed");
  assert.equal(classifyError("something odd"), "model_error");
});
