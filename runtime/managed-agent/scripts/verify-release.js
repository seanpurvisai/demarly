#!/usr/bin/env node
// Verify the built release tarball works on its own: unpack it into .test-tmp/, start the unpacked
// daemon with the Pi engine and a fixture key (no request is made), ask its health through the
// unpacked agentctl, and check that the key never reaches stdout, stderr or the state directory.

import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import { createHash, randomBytes } from "node:crypto";
import { mkdirSync, readFileSync, readdirSync, rmSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { setTimeout as sleep } from "node:timers/promises";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const { version } = JSON.parse(readFileSync(path.join(root, "package.json"), "utf8"));
const tarball = path.join(root, "dist", `demarly-agent-${version}.tar.gz`);
const expected = readFileSync(path.join(root, "dist", `demarly-agent-${version}.sha256`), "utf8").split(/\s+/)[0];
assert.equal(createHash("sha256").update(readFileSync(tarball)).digest("hex"), expected, "digest matches");

const work = path.join(root, ".test-tmp", `release-${randomBytes(4).toString("hex")}`);
const unpacked = path.join(work, "release");
const state = path.join(work, "state");
mkdirSync(unpacked, { recursive: true });
mkdirSync(state, { recursive: true });
const tar = spawnSync("tar", ["-xzf", path.relative(unpacked, tarball).split(path.sep).join("/")], { cwd: unpacked, stdio: "inherit" });
assert.equal(tar.status, 0, "tarball unpacks");
for (const p of ["bin/agentctl.js", "src/pi-engine.js", "deploy/install.sh", "package-lock.json", "node_modules/@earendil-works/pi-agent-core/package.json", "node_modules/@earendil-works/pi-ai/package.json"]) {
  readFileSync(path.join(unpacked, p));
}

const KEY = "sk-or-v1-releasefixture00000000000000000000";
const AGENT = "3f8a2c1e-9b7d-4e6f-a5c4-1d2e3f4a5b6c";
const socket = process.platform === "win32" ? `\\\\.\\pipe\\demarly-agent-release-${randomBytes(4).toString("hex")}` : path.join(work, "agent.sock");
const env = {
  PATH: process.env.PATH,
  SystemRoot: process.env.SystemRoot,
  DEMARLY_AGENT_SOCKET: socket,
  DEMARLY_AGENT_STATE_DIR: state,
  DEMARLY_AGENT_ENGINE: "pi",
  DEMARLY_AGENT_ID: AGENT,
  DEMARLY_AGENT_MODELS: "auto",
  OPENROUTER_API_KEY: KEY,
};
// cwd is the work dir, not the release, so modules resolve from the release's own node_modules.
const daemon = spawn(process.execPath, [path.join(unpacked, "bin", "demarly-agentd.js")], { cwd: work, env });
let logs = "";
daemon.stdout.on("data", (d) => (logs += d));
daemon.stderr.on("data", (d) => (logs += d));

function agentctl(body) {
  const r = spawnSync(process.execPath, [path.join(unpacked, "bin", "agentctl.js")], { cwd: work, env: { PATH: env.PATH, SystemRoot: env.SystemRoot, DEMARLY_AGENT_SOCKET: socket }, input: JSON.stringify(body) });
  return { code: r.status, reply: JSON.parse(r.stdout.toString("utf8")) };
}

try {
  let health;
  for (let i = 0; i < 100; i++) {
    health = agentctl({ v: 1, op: "health", payload: {} });
    if (health.code === 0) break;
    await sleep(100);
  }
  assert.equal(health.code, 0, `daemon answered health: ${logs}`);
  const h = health.reply.result;
  assert.equal(h.ready, true);
  assert.equal(h.engine, "pi");
  assert.equal(h.agent_id, AGENT);
  assert.equal(h.runtime_version, version);
  assert.equal(h.model_mode, "auto");
  assert.deepEqual(h.models, []);
  const refused = agentctl({ v: 1, op: "start_run", payload: { run_id: "r1", session_id: "s1", model_id: "openai/gpt-4o-mini:batch", input: "hi" } });
  assert.equal(refused.code, 1);
  assert.equal(refused.reply.error.code, "model_not_allowed");
  console.log(JSON.stringify(h));
} finally {
  daemon.kill();
  await sleep(300);
}
assert.ok(!logs.includes(KEY), "key not in daemon output");
const stateText = readdirSync(state, { recursive: true, withFileTypes: true })
  .filter((e) => e.isFile())
  .map((e) => readFileSync(path.join(e.parentPath ?? e.path, e.name), "utf8"))
  .join("");
assert.ok(!stateText.includes(KEY), "key not in state");
console.log(logs.trim());
rmSync(work, { recursive: true, force: true });
console.log("release verified");
