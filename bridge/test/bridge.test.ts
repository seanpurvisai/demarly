import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdir, mkdtemp, readFile, rm } from "node:fs/promises";
import { once } from "node:events";
import { join } from "node:path";
import { test } from "node:test";
import { apiOrigin } from "../src/config.ts";
import { invocation, runTurn } from "../src/harness.ts";
import { exited, stopTree } from "../src/process.ts";
import { SCHEMA, parseFrame } from "../src/protocol.ts";
import { StreamParser } from "../src/stream.ts";

const session = "fedcba09-1234-4000-8777-ffccbbdd9988";
const token = "dml_unit_test_token";
const link = "lnk_unit_test";
const input = {
  cwd: process.cwd(), prompt: "Test prompt", session,
  mcp: { url: `http://localhost:8130/mcp/l/${link}`, token },
  signal: new AbortController().signal, emit: () => {},
};

test("validates API origins and pins the MCP path to the enrolled link", () => {
  assert.equal(apiOrigin("http://localhost:8130"), "http://localhost:8130");
  assert.throws(() => apiOrigin("http://example.com"));
  assert.throws(() => apiOrigin("https://user:password@example.com"));
  const job = {
    schema: SCHEMA, type: "job", run_id: session, idempotency_key: "demarly:ho_test:1",
    harness: "claude", job: { input: "input", instructions: "instructions" }, mcp: { path: `/mcp/l/${link}`, token },
  };
  assert.equal(parseFrame(JSON.stringify(job), link).type, "job");
  job.mcp.path = "//unrelated.test/mcp";
  assert.throws(() => parseFrame(JSON.stringify(job), link));
});

test("builds local CLI resume invocations without exposing the token", async () => {
  const runtime = join(process.cwd(), ".runtime");
  await mkdir(runtime, { recursive: true });
  const directory = await mkdtemp(join(runtime, "test-config-"));
  try {
    const claude = await invocation({ kind: "claude", args: [], version: "test" }, input, directory);
    assert.deepEqual(claude.slice(-2), ["--resume", session]);
    assert.ok(claude.includes("--mcp-config"));
    const config = JSON.parse(await readFile(join(directory, "mcp.json"), "utf8"));
    assert.equal(config.mcpServers.demarly.headers.Authorization, "Bearer ${DEMARLY_RUN_MCP_TOKEN}");
    const codex = await invocation({ kind: "codex", args: [], version: "test" }, input);
    assert.deepEqual(codex.slice(0, 3), ["exec", "resume", "--json"]);
    assert.deepEqual(codex.slice(-2), [session, "-"]);
    assert.ok(codex.some((arg) => arg.includes("bearer_token_env_var")));
    assert.ok(![...claude, ...codex].join(" ").includes(token));
  } finally {
    await rm(directory, { recursive: true, force: true });
  }
});

test("parses Claude transcript, usage and cost, redacting a leaked run token", () => {
  const packets: unknown[] = [];
  const parser = new StreamParser("claude", (type, data) => packets.push([type, data]), token);
  parser.parse(JSON.stringify({
    type: "assistant", session_id: session,
    message: { content: [{ type: "tool_use", id: "tool1", name: "mcp__demarly__kb_search" }, {
      type: "text", text: `Result ${token}`,
    }] },
  }));
  parser.parse(JSON.stringify({
    type: "result", subtype: "success", result: `Result ${token}`,
    usage: { output_tokens: 5, cache_read_input_tokens: 3 }, total_cost_usd: 0.001,
  }));
  assert.deepEqual(packets, [
    ["tool.started", { tool_call_id: "tool1", tool_name: "mcp__demarly__kb_search" }],
    ["message.delta", { delta: "Result [redacted]" }],
  ]);
  assert.deepEqual(parser.turn.usage, { output_tokens: 5, cached_tokens: 3 });
  assert.equal(parser.turn.output, "Result [redacted]");
  assert.equal(parser.turn.cost_usd, 0.001);
});

test("parses Codex JSONL complete items and an end-of-turn clarification", () => {
  const packets: string[] = [];
  const parser = new StreamParser("codex", (type) => packets.push(type), token);
  for (const line of [
    { type: "thread.started", thread_id: session },
    { type: "item.started", item: { type: "mcp_tool_call", id: "item", tool: "whoami" } },
    { type: "item.completed", item: { type: "mcp_tool_call", id: "item", status: "failed" } },
    { type: "item.completed", item: { type: "agent_message", text: "DEMARLY_CLARIFY: Which source?" } },
    { type: "turn.completed", usage: { cached_input_tokens: 3, input_tokens: 8 } },
  ]) parser.parse(JSON.stringify(line));
  assert.deepEqual(packets, ["tool.started", "tool.failed"]);
  assert.equal(parser.turn.session_id, session);
  assert.equal(parser.turn.output, "DEMARLY_CLARIFY: Which source?");
  assert.equal(parser.turn.finished, true);
  assert.equal(parser.turn.cost_usd, undefined);
  assert.deepEqual(parser.turn.usage, { input_tokens: 8, cached_tokens: 3 });
});

test("aborts the fake harness while it is running", async () => {
  const abort = new AbortController();
  const result = runTurn({ kind: "codex", args: [], version: "test" }, {
    ...input, prompt: "[slow]", signal: abort.signal,
  });
  abort.abort();
  await assert.rejects(result, { name: "AbortError" });
});

test("stops a child and its process tree", { timeout: 15_000 }, async () => {
  // Inherit stdout so that the close event also waits for the descendant's pipe to close.
  const stub = `const cp = require("node:child_process").spawn(process.execPath,
    ["-e", "setInterval(() => {}, 1000)"], {stdio: ["ignore", "inherit", "ignore"], windowsHide: true});
    console.log(cp.pid); setInterval(() => {}, 1000);`;
  const parent = spawn(process.execPath, ["-e", stub], {
    detached: process.platform !== "win32", windowsHide: true, stdio: ["ignore", "pipe", "ignore"],
  });
  const completion = exited(parent);
  try {
    const [chunk] = await once(parent.stdout, "data");
    const descendant = Number(String(chunk).trim());
    assert.ok(descendant > 0 && parent.pid);
    assert.ok(await stopTree(parent.pid));
    await completion;
    if (process.platform === "win32") assert.throws(() => process.kill(descendant, 0), { code: "ESRCH" });
  } finally {
    if (parent.pid && parent.exitCode === null && parent.signalCode === null) await stopTree(parent.pid);
  }
});
