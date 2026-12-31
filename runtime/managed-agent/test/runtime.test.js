import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { randomBytes } from "node:crypto";
import { once } from "node:events";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { after, test } from "node:test";
import { fileURLToPath } from "node:url";
import { setTimeout as sleep } from "node:timers/promises";

import { createEngine, simulatedReply } from "../src/engines.js";
import { RuntimeError, inputDigest, validateRequest } from "../src/protocol.js";
import { listen, request } from "../src/server.js";
import { RuntimeService } from "../src/service.js";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
// Test state lives inside this package (git-ignored) so nothing is written outside the repo.
const TMP_ROOT = path.join(ROOT, ".test-tmp");
const dirs = [];
function tempDir() {
  mkdirSync(TMP_ROOT, { recursive: true });
  const dir = mkdtempSync(path.join(TMP_ROOT, "state-"));
  dirs.push(dir);
  return dir;
}
after(() => {
  for (const dir of dirs) rmSync(dir, { recursive: true, force: true });
});

const START = { run_id: "run-1", session_id: "sess-1", model_id: "grok-4", input: "Say hello to the team" };

async function service(stateDir, stepMs = 5) {
  return new RuntimeService({ stateDir, engine: createEngine("simulated", { stepMs }) }).open();
}

async function waitFor(svc, runId, state) {
  for (let i = 0; i < 200; i++) {
    const page = svc.readRunEvents({ run_id: runId, after_seq: 0 });
    if (page.state === state) return page;
    await sleep(5);
  }
  throw new Error(`run never reached ${state}`);
}

test("simulated text matches the Python fake provider", () => {
  // Expected values computed with provider.simulated_reply / input_digest in Python.
  assert.deepEqual(simulatedReply("grok-4", "Say hello to the team"), [
    "[simulated grok-4] No model was called; this is the local fake runtime. ",
    'I received 5 words: "Say hello to the team". ',
    "Reply fingerprint b92b53e3.",
  ]);
  assert.equal(inputDigest("s", "m", 'é "x"\n\x7f\u{1F600}'), "0b8fe1f7e7bacc05f9ca0b487a6852073a3784c7b5b38ea4b9b6ccc404071ad3");
});

test("request validation", () => {
  assert.throws(() => validateRequest({ v: 2, op: "health" }), (e) => e.code === "unsupported_protocol");
  assert.throws(() => validateRequest({ v: 1, op: "rm -rf" }), (e) => e.code === "unsupported_operation");
  assert.throws(() => validateRequest({ v: 1, op: "start_run", payload: { ...START, run_id: "../x" } }), (e) => e.code === "invalid_payload");
  assert.throws(() => validateRequest({ v: 1, op: "read_run_events", payload: { run_id: "r", after_seq: -1 } }), (e) => e.code === "invalid_payload");
  assert.throws(() => validateRequest({ v: 1, op: "start_run", payload: { ...START, input: "x".repeat(70_000) } }), (e) => e.code === "invalid_payload");
  assert.deepEqual(validateRequest({ v: 1, op: "health" }), { op: "health", payload: {} });
});

test("start_run is idempotent, rejects conflicts and completes with ordered events", async () => {
  const svc = await service(tempDir());
  assert.deepEqual(await svc.handle("start_run", START), { run_id: "run-1", session_id: "sess-1" });
  assert.deepEqual(await svc.handle("start_run", START), { run_id: "run-1", session_id: "sess-1" });
  await assert.rejects(svc.handle("start_run", { ...START, input: "other" }), (e) => e.code === "run_conflict");
  const page = await waitFor(svc, "run-1", "done");
  assert.deepEqual(page.events.map((e) => e.kind), ["assistant", "assistant", "assistant", "result"]);
  assert.deepEqual(page.events.map((e) => e.seq), [1, 2, 3, 4]);
  assert.equal(page.events[3].text, simulatedReply("grok-4", START.input).join(""));
  const tail = await svc.handle("read_run_events", { run_id: "run-1", after_seq: 3 });
  assert.deepEqual(tail.events.map((e) => e.seq), [4]);
  assert.deepEqual(await svc.handle("read_run_events", { run_id: "nope", after_seq: 0 }), { found: false, events: [], state: "unknown" });
  await svc.close();
});

test("one active run at a time, drain refuses new runs", async () => {
  const svc = await service(tempDir(), 50);
  await svc.handle("start_run", START);
  await assert.rejects(svc.handle("start_run", { ...START, run_id: "run-2" }), (e) => e.code === "runtime_busy" && e.retryable);
  assert.deepEqual(await svc.handle("drain", {}), { draining: true, active_runs: 1 });
  assert.equal((await svc.handle("health", {})).ready, false);
  await waitFor(svc, "run-1", "done");
  await assert.rejects(svc.handle("start_run", { ...START, run_id: "run-3" }), (e) => e.code === "runtime_draining");
  await svc.close();
});

test("cancel stops a running run and tombstones an unknown one", async () => {
  const svc = await service(tempDir(), 50);
  await svc.handle("start_run", START);
  assert.deepEqual(await svc.handle("cancel_run", { run_id: "run-1" }), { confirmed: true });
  assert.deepEqual(await svc.handle("cancel_run", { run_id: "run-1" }), { confirmed: true });
  await sleep(200);
  const page = svc.readRunEvents({ run_id: "run-1", after_seq: 0 });
  assert.equal(page.state, "cancelled");
  assert.equal(page.events.at(-1).kind, "cancelled");

  assert.deepEqual(await svc.handle("cancel_run", { run_id: "late" }), { confirmed: true });
  await svc.handle("start_run", { ...START, run_id: "late" });
  assert.equal(svc.readRunEvents({ run_id: "late", after_seq: 0 }).state, "cancelled");
  await svc.close();
});

test("cancel after completion is not confirmed; failure path", async () => {
  const svc = await service(tempDir());
  await svc.handle("start_run", START);
  await waitFor(svc, "run-1", "done");
  assert.deepEqual(await svc.handle("cancel_run", { run_id: "run-1" }), { confirmed: false });
  await svc.handle("start_run", { ...START, run_id: "run-f", input: "please [fake:fail]" });
  const page = await waitFor(svc, "run-f", "failed");
  assert.deepEqual(page.events.map((e) => e.kind), ["assistant", "failed"]);
  await svc.close();
});

test("journal survives a restart; an interrupted run ends failed, finished runs replay", async () => {
  const dir = tempDir();
  const first = await service(dir);
  await first.handle("start_run", START);
  await waitFor(first, "run-1", "done");
  const slow = new RuntimeService({ stateDir: dir, engine: createEngine("simulated", { stepMs: 10_000 }) });
  // Simulate a crash: start a run in a second instance and abandon it without close().
  await slow.open();
  await slow.handle("start_run", { ...START, run_id: "run-2" });

  const again = await service(dir);
  const done = again.readRunEvents({ run_id: "run-1", after_seq: 0 });
  assert.equal(done.state, "done");
  assert.equal(done.events.length, 4);
  const interrupted = again.readRunEvents({ run_id: "run-2", after_seq: 0 });
  assert.equal(interrupted.state, "failed");
  assert.deepEqual(await again.handle("start_run", START), { run_id: "run-1", session_id: "sess-1" });
  await assert.rejects(again.handle("start_run", { ...START, input: "changed" }), (e) => e.code === "run_conflict");
  slow.runs.get("run-2").controller.abort();
  await again.close();
});

test("pi engine without a credential reports credential_missing instead of pretending", async () => {
  const engine = createEngine("pi", { env: {}, stateDir: tempDir(), models: ["openai/gpt-oss-20b"] });
  const svc = await new RuntimeService({ stateDir: tempDir(), engine }).open();
  const health = await svc.handle("health", {});
  assert.equal(health.ready, false);
  assert.equal(health.reason, "credential_missing");
  assert.deepEqual(health.models, ["openai/gpt-oss-20b"]);
  await assert.rejects(svc.handle("start_run", START), (e) => e instanceof RuntimeError && e.code === "credential_missing");
});

test("health reports agent_id and refuses work when configuration is invalid", async () => {
  const id = "3f8a2c1e-9b7d-4e6f-a5c4-1d2e3f4a5b6c";
  const ok = await new RuntimeService({ stateDir: tempDir(), engine: createEngine("simulated"), agentId: id }).open();
  const health = await ok.handle("health", {});
  assert.equal(health.agent_id, id);
  assert.equal(health.runtime_version, "0.3.1");
  assert.deepEqual(health.models, []);
  assert.equal((await service(tempDir())).health().agent_id, null);

  const bad = await new RuntimeService({ stateDir: tempDir(), engine: createEngine("simulated"), configErrors: ["DEMARLY_AGENT_ID must be a UUID"] }).open();
  assert.equal(bad.health().ready, false);
  assert.equal(bad.health().reason, "config_invalid");
  await assert.rejects(bad.handle("start_run", START), (e) => e.code === "config_invalid");
});

function socketPath() {
  const id = randomBytes(6).toString("hex");
  return process.platform === "win32" ? `\\\\.\\pipe\\demarly-agent-test-${id}` : path.join(tempDir(), "agent.sock");
}

function agentctl(sock, body) {
  return new Promise((resolve) => {
    const child = spawn(process.execPath, [path.join(ROOT, "bin", "agentctl.js")], {
      env: { ...process.env, DEMARLY_AGENT_SOCKET: sock },
    });
    let out = "";
    child.stdout.on("data", (d) => (out += d));
    child.on("close", (code) => resolve({ code, reply: JSON.parse(out) }));
    child.stdin.end(typeof body === "string" ? body : JSON.stringify(body));
  });
}

test("agentctl over the private socket, end to end", async () => {
  const sock = socketPath();
  const svc = await service(tempDir());
  const server = await listen(svc, sock);
  try {
    const health = await agentctl(sock, { v: 1, op: "health", payload: {} });
    assert.equal(health.code, 0);
    assert.equal(health.reply.ok, true);
    assert.equal(health.reply.result.protocol, 1);

    const started = await agentctl(sock, { v: 1, op: "start_run", payload: START });
    assert.deepEqual(started.reply, { v: 1, ok: true, result: { run_id: "run-1", session_id: "sess-1" } });
    await waitFor(svc, "run-1", "done");
    const read = await agentctl(sock, { v: 1, op: "read_run_events", payload: { run_id: "run-1", after_seq: 0 } });
    assert.equal(read.reply.result.state, "done");

    const bad = await agentctl(sock, "not json");
    assert.equal(bad.code, 1);
    assert.equal(bad.reply.error.code, "invalid_json");
    const conflict = await agentctl(sock, { v: 1, op: "start_run", payload: { ...START, input: "x" } });
    assert.equal(conflict.code, 1);
    assert.deepEqual(conflict.reply.error, { code: "run_conflict", message: "run ID reused with different input", retryable: false });
  } finally {
    server.close();
    await svc.close();
  }
  const down = await agentctl(sock, { v: 1, op: "health", payload: {} });
  assert.equal(down.code, 3);
  assert.equal(down.reply.error.code, "runtime_unreachable");
  assert.equal(down.reply.error.retryable, true);
});

const unavailable = { code: "journal_unavailable", retryable: true };
const read = (svc) => svc.handle("read_run_events", { run_id: START.run_id });

async function interruptedJournal(dir) {
  const svc = await service(dir, 10_000);
  await svc.handle("start_run", START);
  await svc.close();
  return path.join(svc.journal.dir(START.run_id), "events.jsonl");
}

test("restart repairs a partial UTF-8 tail or missing delimiter exactly once", async () => {
  const first = JSON.stringify({ seq: 1, kind: "assistant", text: "café" });
  const torn = Buffer.from('{"seq":2,"kind":"assistant","text":"界').subarray(0, -1);
  for (const bytes of [Buffer.concat([Buffer.from(first + "\n"), torn]), Buffer.from(first)]) {
    const dir = tempDir();
    const file = await interruptedJournal(dir);
    writeFileSync(file, bytes);
    for (let i = 0; i < 2; i++) {
      const svc = await service(dir);
      const page = await read(svc);
      assert.equal(page.state, "failed");
      assert.deepEqual(page.events.map((e) => [e.seq, e.kind]), [[1, "assistant"], [2, "failed"]]);
      const lines = readFileSync(file, "utf8").split("\n");
      assert.deepEqual(lines, [first, JSON.stringify(JSON.parse(lines[1])), ""]);
      assert.equal(JSON.parse(lines[1]).seq, 2);
      await svc.close();
    }
  }
});

test("a complete result without a newline retains its text and usage on restart", async () => {
  const dir = tempDir();
  const file = await interruptedJournal(dir);
  const result = { seq: 1, kind: "result", text: "[Incomplete] partial answer", usage: { input: 2, output: 4, total_tokens: 6 } };
  writeFileSync(file, JSON.stringify(result));
  const svc = await service(dir);
  assert.deepEqual(await read(svc), { found: true, state: "done", events: [result] });
  assert.equal(readFileSync(file, "utf8"), JSON.stringify(result) + "\n");
  await svc.close();
});

const restartLine = (seq, at = 123) =>
  JSON.stringify({ seq, kind: "failed", at, text: "interrupted by a runtime restart" }) + "\n";

test("legacy restart failures joined to torn events recover exactly once", async () => {
  const first = '{"seq":1,"kind":"assistant","at":100,"text":"hello"}\n';
  const torn = Buffer.from('{"seq":2,"kind":"result","at":110,"text":"界').subarray(0, -1);
  for (const suffix of [restartLine(2), restartLine(2) + restartLine(2, 124)]) {
    const dir = tempDir();
    const file = await interruptedJournal(dir);
    writeFileSync(file, Buffer.concat([Buffer.from(first), torn, Buffer.from(suffix)]));
    for (let i = 0; i < 2; i++) {
      const svc = await service(dir);
      assert.equal(svc.health().ready, true);
      await svc.handle("start_run", START);
      const page = await read(svc);
      assert.equal(page.state, "failed");
      assert.deepEqual(page.events.map((e) => [e.seq, e.kind]), [[1, "assistant"], [2, "failed"]]);
      assert.equal(readFileSync(file, "utf8"), first + restartLine(2));
      await svc.close();
    }
  }
});

test("legacy missing newline and short disk writes preserve the first failed outcome", async () => {
  const assistant = JSON.stringify({ seq: 1, kind: "assistant", at: 120, text: "Notes" });
  const engineError = JSON.stringify({ seq: 1, kind: "failed", at: 122, text: "engine_error" }) + "\n";
  for (const [bytes, expected] of [
    [assistant + restartLine(2), assistant + "\n" + restartLine(2)],
    [assistant + restartLine(2) + restartLine(1, 124), assistant + "\n" + restartLine(2)],
    [assistant.slice(0, -3) + engineError + restartLine(1), engineError],
  ]) {
    const dir = tempDir();
    const file = await interruptedJournal(dir);
    writeFileSync(file, bytes);
    for (let i = 0; i < 2; i++) {
      const svc = await service(dir);
      assert.equal(svc.health().ready, true);
      const page = await read(svc);
      assert.equal(page.state, "failed");
      assert.equal(page.events.filter((e) => e.kind === "failed").length, 1);
      assert.equal(readFileSync(file, "utf8"), expected);
      await svc.close();
    }
  }
});

test("a legacy result may tear anywhere in its escaped text and usage record", async () => {
  const dir = tempDir();
  const file = await interruptedJournal(dir);
  const failure = Buffer.from(restartLine(1));
  for (const usage of [
    { input: 4, output: 6, total_tokens: 10, cost_usd: 1e-7 },
    { input: 1e-7, output: 1e21, total_tokens: Number.MAX_VALUE, cost_usd: -0.01 },
    { input: Number.MIN_VALUE, output: 0.000001, total_tokens: 1e20, cost_usd: -1.2e25 },
    { input: 0, output: 0, total_tokens: 0, cost_usd: Infinity }, // Pi cost rounding overflow writes null
  ]) {
    const line = Buffer.from(JSON.stringify({ seq: 1, kind: "result", at: 120, text: 'Notes "one" and two', usage }));
    for (let cut = 1; cut < line.length; cut++) {
      const prefix = line.subarray(0, cut);
      writeFileSync(file, Buffer.concat([prefix, failure]));
      const svc = await service(dir);
      assert.equal(svc.health().ready, true, prefix.toString());
      assert.equal((await read(svc)).state, "failed");
      assert.deepEqual(readFileSync(file), failure);
      await svc.close();
    }
  }
});

test("impossible usage prefixes leave both torn tails and joined failures untouched", async () => {
  const dir = tempDir();
  const file = await interruptedJournal(dir);
  const start = '{"seq":1,"kind":"result","at":120,"text":"ok","usage":{"input":';
  for (const value of [
    "1e999", "1e+309", "1e-325", "1e+0", "1e-0", "1.0e", "0.000000", "-1", "null",
    '1e+2,"output":', '1,"output":1e999', '1,"output":2,"total_tokens":-',
    '1,"output":2,"total_tokens":3,"cost_usd":-1e999',
    '1,"output":2,"total_tokens":3,"cost_usd":-0.010}',
  ]) {
    for (const suffix of ["", restartLine(1)]) {
      const bytes = Buffer.from(start + value + suffix);
      writeFileSync(file, bytes);
      const svc = await service(dir);
      assert.equal(svc.health().reason, "journal_unavailable", value);
      assert.deepEqual(readFileSync(file), bytes);
      await svc.close();
    }
  }
});

test("only the exact legacy restart failure can end a cancellation tombstone as failed", async () => {
  const dir = tempDir();
  const svc = await service(dir);
  await svc.handle("cancel_run", START);
  await svc.close();
  const file = path.join(svc.journal.dir(START.run_id), "events.jsonl");
  for (const bytes of [
    restartLine(1).replace("restart", "failure"),
    restartLine(1).replace('"at":123,', ""),
    restartLine(1).replace('"at":123', '"at":123,"extra":true'),
    '{"seq":1,"kind":"result"}\n',
  ]) {
    writeFileSync(file, bytes);
    const blocked = await service(dir);
    assert.equal(blocked.health().reason, "journal_unavailable");
    assert.equal(readFileSync(file, "utf8"), bytes);
    await blocked.close();
  }
  writeFileSync(file, restartLine(1));
  const recovered = await service(dir);
  assert.equal(recovered.health().ready, true);
  await recovered.handle("start_run", START);
  assert.equal((await read(recovered)).state, "failed");
  assert.deepEqual(await recovered.handle("cancel_run", START), { confirmed: false });
  assert.equal(readFileSync(file, "utf8"), restartLine(1));
  await recovered.close();
});

test("corruption blocks work without rewriting the journal", async () => {
  const dir = tempDir();
  const file = await interruptedJournal(dir);
  const first = '{"seq":1,"kind":"assistant"}\n';
  const torn = first + '{"seq":2,"kind":"assistant","at":110,"text":"partial';
  for (const bytes of [
    first + "{bad" + restartLine(2),
    first + '{"seq":3,"kind":"assi' + restartLine(2),
    first + '{"seq":2,"kind":"assistant","text":42' + restartLine(2),
    first + '{"seq":2,"kind":"assistant","at":110,"bad":' + restartLine(2),
    first + '{"seq":2,"kind":"result","at":9999999999999999999999' + restartLine(2),
    first + '{"seq":2,"kind":"result"}' + restartLine(2),
    first + '{"seq":2,"kind":"assistant","at":110,"text":"valid"}' + restartLine(2),
    first + '{"seq":2,"kind":"assistant","at":110,"text":"valid","extra":true}' + restartLine(3),
    torn + '","extra":true' + restartLine(2).replace("interrupted by a runtime restart", "engine_error"),
    torn + '","extra":true' + restartLine(2),
    torn + '","usage":{' + restartLine(2),
    first + '{"seq":2,"kind":"result","at":110,"text":"ok","usage":{"unknown":' + restartLine(2),
    torn + restartLine(3),
    torn + restartLine(2).replace("restart", "failure"),
    torn + restartLine(2) + '{"seq":3,"kind":"result"}\n',
    first + '{bad}\n{"seq":2,"kind":"result"}\n',
    first + "{broken",
    first + first,
    first + '{"seq":3,"kind":"result"}',
    first + '{"seq":2,"kind":"unknown"}\n',
    '{"seq":1,"kind":"cancelled"}\n{"seq":2,"kind":"result"}\n',
  ]) {
    writeFileSync(file, bytes);
    const svc = await service(dir);
    assert.equal(svc.health().ready, false);
    await assert.rejects(read(svc), unavailable);
    await assert.rejects(svc.handle("start_run", START), unavailable);
    await assert.rejects(svc.handle("cancel_run", START), unavailable);
    assert.equal(readFileSync(file, "utf8"), bytes);
    await svc.close();
  }
});

test("uncertain result and cancellation writes never trigger a second terminal append", async () => {
  for (const cancel of [false, true]) {
    const dir = tempDir();
    const svc = await service(dir, cancel ? 10_000 : 1);
    const append = svc.journal.appendEvent.bind(svc.journal);
    svc.journal.appendEvent = async (id, event) => {
      await append(id, event);
      if (event.kind !== "assistant") throw new Error("sync failure");
    };
    await svc.handle("start_run", START);
    if (cancel) await assert.rejects(svc.handle("cancel_run", START), unavailable);
    await svc.runs.get(START.run_id).done;
    assert.equal(svc.health().reason, "journal_unavailable");
    await assert.rejects(read(svc), unavailable);
    await assert.rejects(svc.handle("cancel_run", START), unavailable);
    await svc.close();

    const again = await service(dir);
    assert.equal((await read(again)).state, cancel ? "cancelled" : "done");
    assert.deepEqual(await again.handle("cancel_run", START), { confirmed: cancel });
    await again.close();
  }
});

test("full storage during restart keeps health available until a clean replay", async () => {
  const stateDir = tempDir();
  await interruptedJournal(stateDir);
  const svc = new RuntimeService({ stateDir, engine: createEngine("simulated") });
  svc.journal.appendEvent = async () => { throw Object.assign(new Error(), { code: "ENOSPC" }); };
  await svc.open();
  assert.equal(svc.health().ready, false);
  await assert.rejects(read(svc), unavailable);
  await assert.rejects(svc.handle("start_run", { ...START, run_id: "other" }), unavailable);
  await svc.close();
  const again = await service(stateDir);
  assert.equal((await read(again)).state, "failed");
  await again.close();
});

test("a failed tombstone append stays unconfirmed until durable recovery", async () => {
  const dir = tempDir();
  const svc = await service(dir);
  const runDir = svc.journal.dir(START.run_id);
  const file = path.join(runDir, "events.jsonl");
  mkdirSync(file, { recursive: true }); // real filesystem write failure
  await assert.rejects(svc.handle("cancel_run", START), unavailable);
  await assert.rejects(svc.handle("start_run", START), unavailable);
  await svc.close();
  rmSync(file, { recursive: true });
  const recovered = await service(dir);
  assert.equal((await read(recovered)).state, "cancelled");
  await recovered.close();

  const line = readFileSync(file, "utf8").trimEnd();
  writeFileSync(file, line);
  const again = await service(dir);
  await again.handle("start_run", START);
  assert.equal((await read(again)).state, "cancelled");
  assert.equal(readFileSync(file, "utf8"), line + "\n");
  await again.close();
});

test("daemon reports storage loss, exits nonzero and replays after ENOSPC clears", { timeout: 15_000 }, async (t) => {
  const journal = new URL("../src/journal.js", import.meta.url);
  const inject = `
    import { Journal } from ${JSON.stringify(journal.href)};
    const append = Journal.prototype.appendEvent;
    Journal.prototype.appendEvent = async () => {
      Journal.prototype.appendEvent = append;
      throw Object.assign(new Error(), { code: "ENOSPC" });
    };
  `;
  for (const startup of [true, false]) {
    const dir = tempDir();
    if (startup) await interruptedJournal(dir);
    const sock = socketPath();
    const call = (op, payload = {}) => request(sock, { v: 1, op, payload });
    async function launch(args) {
      const child = spawn(process.execPath, [...args, path.join(ROOT, "bin", "demarly-agentd.js")], {
        env: {
          PATH: process.env.PATH,
          SystemRoot: process.env.SystemRoot,
          DEMARLY_AGENT_ENGINE: "simulated",
          DEMARLY_AGENT_STATE_DIR: dir,
          DEMARLY_AGENT_SOCKET: sock,
        },
      });
      t.after(() => child.kill());
      await once(child.stdout, "data"); // listening
      return child;
    }

    const daemon = await launch(["--import", "data:text/javascript," + encodeURIComponent(inject)]);
    const exited = once(daemon, "exit");
    if (!startup) {
      assert.equal((await call("health")).result.ready, true);
      assert.equal((await call("cancel_run", START)).error.code, "journal_unavailable");
    }
    const health = (await call("health")).result;
    assert.equal(health.ready, false);
    assert.equal(health.reason, "journal_unavailable");
    assert.equal((await call("start_run", START)).error.code, "journal_unavailable");
    assert.deepEqual(await exited, [1, null]);

    const restarted = await launch([]);
    assert.equal((await call("health")).result.ready, true);
    const page = (await call("read_run_events", START)).result;
    assert.equal(page.state, startup ? "failed" : "cancelled");
    assert.equal(page.events.length, 1);
    restarted.kill();
    await once(restarted, "exit");
  }
});
