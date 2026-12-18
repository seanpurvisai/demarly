import { spawn } from "node:child_process";
import { constants } from "node:fs";
import { access, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { delimiter, join } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { exec, exited, stopTree } from "./process.ts";
import type { HarnessKind } from "./protocol.ts";
import { UUID } from "./protocol.ts";
import { StreamParser } from "./stream.ts";
import type { Emit, Turn } from "./stream.ts";

export interface Harness {
  kind: HarnessKind;
  version: string;
  command?: string;
  args: string[];
}

export interface TurnOptions {
  cwd: string;
  prompt: string;
  session?: string;
  mcp: { url: string; token: string };
  signal: AbortSignal;
  emit: Emit;
  tempRoot?: string;
}

const MCP_ENV = "DEMARLY_RUN_MCP_TOKEN";
const ENV_KEYS = /^(path|pathext|home|userprofile|homedrive|homepath|username|user|logname|systemroot|windir|comspec|appdata|localappdata|temp|tmp|tmpdir|programfiles(?:\(x86\))?|programdata|lang|lc_\w+|xdg_\w+|codex_home|claude_config_dir|ssh_auth_sock|ssl_cert_file|node_extra_ca_certs)$/i;

function harnessEnv(): NodeJS.ProcessEnv {
  return Object.fromEntries(Object.entries(process.env).filter(([key]) => ENV_KEYS.test(key)));
}

async function isExecutable(path: string): Promise<boolean> {
  try {
    await access(path, constants.X_OK);
    return true;
  } catch {
    return false;
  }
}

async function locate(kind: HarnessKind): Promise<{ command: string; args: string[] } | undefined> {
  const windows = process.platform === "win32";
  for (const dir of (process.env.PATH ?? "").split(delimiter).filter(Boolean)) {
    const binary = join(dir.replaceAll('"', ""), windows ? `${kind}.exe` : kind);
    if (await isExecutable(binary)) return { command: binary, args: [] };
    if (windows) {
      // Invoke known npm launchers through Node, avoiding shell expansion of any arguments on Windows.
      const entry = kind === "claude" ? ["@anthropic-ai", "claude-code", "cli.js"]
        : ["@openai", "codex", "bin", "codex.js"];
      const candidates = [join(dir, "node_modules", ...entry), join(dir, "..", ...entry)];
      for (const candidate of candidates) {
        if (await isExecutable(candidate)) return { command: process.execPath, args: [candidate] };
      }
    }
  }
}

export async function detectHarnesses(fake: boolean): Promise<Harness[]> {
  const kinds = ["claude", "codex"] as const;
  if (fake) return kinds.map((kind) => ({ kind, version: "fake-1.0.0", args: [] }));
  const detected = await Promise.all(kinds.map(async (kind): Promise<Harness | undefined> => {
    const binary = await locate(kind);
    if (!binary) return;
    try {
      const { stdout } = await exec(binary.command, [...binary.args, "--version"], {
        env: harnessEnv(), timeout: 8000, windowsHide: true, maxBuffer: 8192,
      });
      const version = stdout.trim().replace(/\s+/g, " ").slice(0, 200);
      if (version) return { kind, version, ...binary };
    } catch {
      // A failed version probe leaves the harness offline.
    }
  }));
  return detected.filter((h): h is Harness => h !== undefined);
}

export async function invocation(harness: Harness, options: TurnOptions, configDir?: string): Promise<string[]> {
  const session = options.session;
  if (session && !UUID.test(session)) throw new Error("Invalid local harness session.");
  if (harness.kind === "claude") {
    if (!configDir) throw new Error("Claude requires a temporary MCP configuration.");
    const config = join(configDir, "mcp.json");
    await writeFile(config, JSON.stringify({
      mcpServers: { demarly: { type: "http", url: options.mcp.url, headers: { Authorization: "Bearer ${DEMARLY_RUN_MCP_TOKEN}" } } },
    }), { mode: 0o600 });
    const resume = session ? ["--resume", session] : [];
    return [...harness.args, "-p", "--output-format", "stream-json", "--verbose", "--strict-mcp-config",
      "--mcp-config", config, "--permission-mode", "dontAsk", "--allowedTools", "mcp__demarly", ...resume];
  }
  const config = `mcp_servers.demarly={url=${JSON.stringify(options.mcp.url)},bearer_token_env_var="${MCP_ENV}"}`;
  const overrides = ["-c", config, "-c", 'approval_policy="never"', "-c", 'sandbox_mode="workspace-write"'];
  return [...harness.args, "exec", ...(session ? ["resume"] : []), "--json", "--skip-git-repo-check",
    ...overrides, ...(session ? [session, "-"] : ["-"])];
}

async function fakeTurn({ prompt, session, signal, emit }: TurnOptions): Promise<Turn> {
  if (prompt.includes("[slow]")) await delay(60_000, undefined, { signal });
  const session_id = session ?? "a1cccccc-1111-4111-8111-111111111111";
  const output = !session && prompt.includes("[ask]") ? "DEMARLY_CLARIFY: What detail should I include?"
    : `Fake harness echo:\n${prompt.slice(0, 18_000)}`;
  if (!output.startsWith("DEMARLY_CLARIFY:")) emit("message.delta", { delta: output });
  return { output, session_id, failed: false, finished: true };
}

export async function runTurn(harness: Harness, options: TurnOptions): Promise<Turn> {
  const { signal } = options;
  signal.throwIfAborted();
  if (!harness.command) return fakeTurn(options);
  const temp = harness.kind === "claude" ? await mkdtemp(join(options.tempRoot ?? tmpdir(), "demarly-mcp-")) : undefined;
  try {
    const args = await invocation(harness, options, temp);
    signal.throwIfAborted();
    const child = spawn(harness.command, args, {
      cwd: options.cwd, env: { ...harnessEnv(), [MCP_ENV]: options.mcp.token },
      detached: process.platform !== "win32", windowsHide: true, stdio: ["pipe", "pipe", "ignore"],
    });
    const close = exited(child);
    let stopping: Promise<boolean> | undefined;
    let rejectUnconfirmed: (error: Error) => void = () => {};
    const unconfirmed = new Promise<never>((_, reject) => {
      rejectUnconfirmed = reject;
    });
    const stop = () => {
      if (child.pid === undefined || stopping) return;
      stopping = stopTree(child.pid);
      void stopping.then((confirmed) => {
        if (!confirmed) rejectUnconfirmed(new Error("Could not confirm the process tree stopped."));
      });
    };
    signal.addEventListener("abort", stop, { once: true });
    child.stdin.on("error", () => {});
    child.stdin.end(options.prompt);
    const parser = new StreamParser(harness.kind, options.emit, options.mcp.token);
    try {
      const result = readLines(child.stdout, (line) => parser.parse(line)).then(() => close);
      const code = await Promise.race([result, unconfirmed]);
      if (stopping && !(await stopping)) throw new Error("Could not confirm the process tree stopped.");
      signal.throwIfAborted();
      if (code !== 0) parser.turn.failed = true;
      return parser.turn;
    } finally {
      signal.removeEventListener("abort", stop);
      // If parsing or the stream failed before close, end the same process group before returning.
      if (child.exitCode === null && child.signalCode === null) stop();
      if (stopping && !(await stopping)) {
        child.stdout.destroy();
        child.unref();
      } else if (stopping) {
        await close;
      }
    }
  } finally {
    if (temp) await rm(temp, { recursive: true, force: true, maxRetries: 3 });
  }
}

async function readLines(stream: NodeJS.ReadableStream, onLine: (line: string) => void): Promise<void> {
  stream.setEncoding("utf8");
  const limit = 8 * 1024 * 1024;
  let pending = "";
  let skipping = false;
  for await (const chunk of stream) {
    const lines = String(chunk).split("\n");
    const last = lines.pop() ?? "";
    for (const line of lines) {
      if (!skipping && pending.length + line.length <= limit) onLine(pending + line);
      pending = "";
      skipping = false;
    }
    if (skipping) continue;
    pending += last;
    if (pending.length > limit) {
      skipping = true;
      pending = "";
    }
  }
  if (pending) onLine(pending);
}
