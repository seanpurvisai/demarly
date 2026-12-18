// Runtime configuration from the environment set by the systemd unit (deploy/demarly-agent.service),
// which loads the root-only /etc/demarly-agent/agent.env. Problems are collected in `errors` instead
// of thrown so the daemon still answers `health` with a clear reason rather than crash-looping.
//
// The model credential (OPENROUTER_API_KEY) is deliberately NOT read here: the Pi engine takes it
// once, keeps it in a closure and removes it from process.env. Config objects never hold it, so
// nothing that logs or serialises config can leak it.

export const DEFAULT_MODELS = ["openai/gpt-oss-20b"];
export const DYNAMIC_MODELS = "auto";

// OpenRouter model IDs: <vendor>/<model>[:<variant>], lowercase. `:batch` entries are deferred
// batch endpoints and never fit an interactive run.
export const MODEL_ID_RE = /^[a-z0-9][a-z0-9._-]{0,63}\/[a-z0-9][a-z0-9._-]{0,127}(:[a-z0-9-]{1,20})?$/;
const ROUTED_MODEL_ID_RE = /^[A-Za-z0-9][A-Za-z0-9._-]*\/[A-Za-z0-9][A-Za-z0-9._:+-]*$/;
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

export function isRoutedModelId(id) {
  return typeof id === "string" && id.length <= 200 && id === id.trim() && ROUTED_MODEL_ID_RE.test(id)
    && !id.toLowerCase().endsWith(":batch");
}

function int(env, name, fallback, min, max, errors) {
  const raw = env[name];
  if (raw === undefined || raw === "") return fallback;
  const value = /^\d+$/.test(raw) ? Number.parseInt(raw, 10) : NaN;
  if (!Number.isSafeInteger(value) || value < min || value > max) {
    errors.push(`${name} must be an integer from ${min} to ${max}`);
    return fallback;
  }
  return value;
}

export function parseModels(raw, errors = []) {
  if (raw === undefined || raw.trim() === "") return [...DEFAULT_MODELS];
  if (raw.trim() === DYNAMIC_MODELS) return DYNAMIC_MODELS;
  const models = [];
  for (const part of raw.split(",")) {
    const id = part.trim();
    if (!id) continue;
    if (!MODEL_ID_RE.test(id) || id.endsWith(":batch")) {
      errors.push("DEMARLY_AGENT_MODELS has an entry that is not an OpenRouter model ID");
      continue;
    }
    if (!models.includes(id)) models.push(id);
  }
  if (models.length === 0) errors.push("DEMARLY_AGENT_MODELS lists no usable model");
  if (models.length > 32) errors.push("DEMARLY_AGENT_MODELS lists more than 32 models");
  return models;
}

export function parseAgentId(raw, errors = []) {
  if (raw === undefined || raw.trim() === "") return null;
  const id = raw.trim().toLowerCase();
  if (!UUID_RE.test(id)) {
    errors.push("DEMARLY_AGENT_ID must be a UUID");
    return null;
  }
  return id;
}

export function loadConfig(env = process.env) {
  const errors = [];
  const defaultSocket = process.platform === "win32" ? "\\\\.\\pipe\\demarly-agent" : "/run/demarly-agent/agent.sock";
  const engine = env.DEMARLY_AGENT_ENGINE || "simulated";
  if (engine !== "simulated" && engine !== "pi") errors.push("DEMARLY_AGENT_ENGINE must be simulated or pi");
  return {
    socketPath: env.DEMARLY_AGENT_SOCKET || defaultSocket,
    stateDir: env.DEMARLY_AGENT_STATE_DIR || "/var/lib/demarly-agent",
    engine,
    agentId: parseAgentId(env.DEMARLY_AGENT_ID, errors),
    stepMs: int(env, "DEMARLY_AGENT_STEP_MS", 200, 0, 60_000, errors),
    maxActive: int(env, "DEMARLY_AGENT_MAX_ACTIVE", 1, 1, 8, errors),
    models: engine === "pi" ? parseModels(env.DEMARLY_AGENT_MODELS, errors) : [],
    runTimeoutMs: int(env, "DEMARLY_AGENT_RUN_TIMEOUT_MS", 300_000, 5_000, 3_600_000, errors),
    maxOutputTokens: int(env, "DEMARLY_AGENT_MAX_OUTPUT_TOKENS", 4096, 64, 65_536, errors),
    historyTurns: int(env, "DEMARLY_AGENT_HISTORY_TURNS", 20, 0, 200, errors),
    historyBytes: int(env, "DEMARLY_AGENT_HISTORY_BYTES", 256 * 1024, 0, 4 * 1024 * 1024, errors),
    errors,
  };
}
