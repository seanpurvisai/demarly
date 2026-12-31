#!/usr/bin/env node
// The supervised runtime daemon. systemd starts it as the unprivileged demarly-agent user.
// It logs lifecycle lines only; run input, model output and payloads are never logged.

import { loadConfig } from "../src/config.js";
import { createEngine } from "../src/engines.js";
import { RUNTIME_VERSION } from "../src/protocol.js";
import { listen } from "../src/server.js";
import { RuntimeService } from "../src/service.js";

// Credentials (OPENROUTER_API_KEY) are taken by the Pi engine and removed from process.env;
// only their presence is ever reported, never their value.

const config = loadConfig();
const engine = createEngine(config.errors.some((e) => e.startsWith("DEMARLY_AGENT_ENGINE")) ? "simulated" : config.engine, {
  stepMs: config.stepMs,
  stateDir: config.stateDir,
  models: config.models,
  runTimeoutMs: config.runTimeoutMs,
  maxOutputTokens: config.maxOutputTokens,
  historyTurns: config.historyTurns,
  historyBytes: config.historyBytes,
});
const service = await new RuntimeService({
  stateDir: config.stateDir,
  engine,
  maxActive: config.maxActive,
  agentId: config.agentId,
  configErrors: config.errors,
  onStorageError() {
    // Leave time for the failing request and health probes, then let systemd
    // restart and replay even if an aborted engine never settles.
    console.error("demarly-agentd journal_unavailable, exiting in 2 seconds");
    setTimeout(() => process.exit(1), 2_000);
  },
}).open();
const server = await listen(service, config.socketPath);
const health = service.health();
console.log(
  `demarly-agentd ${RUNTIME_VERSION} listening engine=${engine.name} models=${health.model_mode ?? health.models.length} ` +
    `agent_id=${config.agentId ? "set" : "unset"} ready=${health.ready}${health.reason ? ` reason=${health.reason}` : ""}`,
);
for (const problem of config.errors) console.log(`demarly-agentd config: ${problem}`);

let stopping = false;
async function shutdown(signal) {
  if (stopping) return;
  stopping = true;
  console.log(`demarly-agentd stopping on ${signal}`);
  server.close();
  await service.close();
  process.exit(service.storageError ? 1 : 0);
}
process.on("SIGTERM", () => void shutdown("SIGTERM"));
process.on("SIGINT", () => void shutdown("SIGINT"));
