import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdir, mkdtemp, rm } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { join } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { exited, stopTree } from "../src/process.ts";

const directory = fileURLToPath(new URL("../", import.meta.url));
const apiDir = fileURLToPath(new URL("../../api/", import.meta.url));
const api = "http://127.0.0.1:8130";
const runtime = join(directory, ".runtime");
await mkdir(runtime, { recursive: true });
const scratch = await mkdtemp(join(runtime, "e2e-"));
const configDir = join(scratch, "config");
const env = {
  ...process.env,
  DEMARLY_NO_ENV_FILE: "1", DATABASE_URL: "postgresql://demarly:demarly@localhost:5433/demarly_bridge",
  DATA_DIR: join(scratch, "api-data"), AUTH_MODE: "local", JOBS_WORKER: "true", DEMARLY_FEATURES: "",
  COMPOSIO_API_KEY: "", ROUTER_MODEL_BASE_URL: "", ROUTER_MODEL_API_KEY: "", ROUTER_MODEL: "",
  EMBEDDINGS_BASE_URL: "", EMBEDDINGS_API_KEY: "", EMBEDDINGS_MODEL: "", SECRETS_KEY: "",
};
const children = [];

function child(command, args, cwd) {
  const process = spawn(command, args, {
    cwd, env, detached: globalThis.process.platform !== "win32", stdio: "inherit", windowsHide: true,
  });
  const completion = exited(process);
  children.push({ process, completion });
  return { process, completion };
}

async function stopChild({ process, completion }) {
  if (process.exitCode === null && process.signalCode === null && process.pid !== undefined) await stopTree(process.pid);
  await completion;
}

async function startApi() {
  const server = child("uv", ["run", "python", "-m", "uvicorn", "demarly.main:create_app", "--factory",
    "--port", "8130", "--ws-max-size", "262144", "--no-access-log"], apiDir);
  await eventually(() => request("GET", "/api/health").catch(() => null), "local API");
  return server;
}

async function request(method, path, body, status = 200) {
  const response = await fetch(api + path, {
    method, signal: AbortSignal.timeout(5000),
    ...(body === undefined ? {} : { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  });
  assert.equal(response.status, status, `${method} ${path} returned ${response.status}`);
  return status === 204 ? undefined : response.json();
}

async function eventually(test, description) {
  const deadline = Date.now() + 25_000;
  while (Date.now() < deadline) {
    const result = await test();
    if (result) return result;
    await delay(250);
  }
  assert.fail(`Timed out waiting for ${description}.`);
}

async function handoffFor(agent, detail) {
  const thread = await request("POST", "/api/desk/threads", { title: detail }, 201);
  await request("POST", `/api/desk/threads/${thread.id}/messages`, { text: `@${agent.name} ${detail}` }, 201);
  return eventually(async () => {
    const response = await request("GET", `/api/desk/threads/${thread.id}/messages`);
    const messages = Array.isArray(response) ? response : response.messages;
    return messages.find((message) => message.kind === "handoff")?.data?.handoff_id;
  }, "Desk to route the handoff");
}

async function state(id, expected) {
  return eventually(async () => {
    const handoff = await request("GET", `/api/handoffs/${id}`);
    if (handoff.state === expected) return handoff;
    assert.ok(!["done", "failed", "expired", "cancelled"].includes(handoff.state),
      `Expected ${expected}, received ${handoff.state}: ${handoff.error ?? ""}`);
  }, `handoff state ${expected}`);
}

let linkId;
try {
  const alreadyListening = await fetch(api, { signal: AbortSignal.timeout(1000) }).then(() => true, () => false);
  assert.ok(!alreadyListening, "Port 8130 is already in use.");
  assert.equal(await child("uv", ["run", "python", "-m", "demarly.scripts.migrate", "--create"], apiDir).completion, 0);
  const server = await startApi();
  const created = await request("POST", "/api/bridge/links", { label: "Bridge smoke" }, 201);
  linkId = created.link.id;
  const enrollCli = child(process.execPath, ["src/cli.ts", "enroll", "--api", api, "--code", created.code,
    "--config-dir", configDir], directory);
  assert.equal(await enrollCli.completion, 0);
  await request("POST", "/api/bridge/enroll", { code: created.code }, 401);
  child(process.execPath, ["src/cli.ts", "start", "--fake", "--config-dir", configDir], directory);
  const harnesses = await eventually(async () => {
    const { links } = await request("GET", "/api/bridge/links");
    const link = links.find((value) => value.id === linkId && value.online);
    assert.ok(!link || link.harnesses.length === 2);
    return link?.harnesses;
  }, "fake harness registration");
  const agent = await request("GET", `/api/agents/${harnesses.find((h) => h.kind === "claude").agent_id}`);
  const codex = await request("GET", `/api/agents/${harnesses.find((h) => h.kind === "codex").agent_id}`);
  assert.equal(agent.product, "claude_code");
  assert.equal(agent.adapter_type, "bridge");
  assert.equal(codex.product, "codex");
  assert.equal(codex.adapter_type, "bridge");

  const regular = await handoffFor(agent, "Echo the bridge smoke marker");
  assert.match((await state(regular, "done")).result.summary, /Fake harness echo:[\s\S]+bridge smoke marker/);
  const ask = await handoffFor(agent, "Ask me before you finish [ask]");
  const pending = await state(ask, "needs_input");
  assert.match(pending.question.text, /What detail/);
  await stopChild(server);
  await startApi();
  await request("POST", `/api/handoffs/${ask}/answer`, { text: "Include the blue marker" });
  assert.match((await state(ask, "done")).result.summary, /Include the blue marker/);
  const slow = await handoffFor(agent, "Wait for me to stop this [slow]");
  await state(slow, "working");
  await request("POST", `/api/handoffs/${slow}/cancel`);
  await state(slow, "cancelled");
  await request("DELETE", `/api/bridge/links/${linkId}`, undefined, 204);
  linkId = undefined;
  console.log("Passed enrollment, Desk routing, fake result, reconnect, clarification, stop and revocation.");
} finally {
  if (linkId) await request("DELETE", `/api/bridge/links/${linkId}`, undefined, 204).catch(() => {});
  for (const process of children.reverse()) await stopChild(process);
  // This is the uniquely created run directory under bridge/.runtime.
  await rm(scratch, { recursive: true, force: true, maxRetries: 3 });
}
