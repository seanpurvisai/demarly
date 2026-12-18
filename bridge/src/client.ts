import { randomUUID } from "node:crypto";
import { mkdir } from "node:fs/promises";
import { join } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import WebSocket from "ws";
import type { Config } from "./config.ts";
import { runTurn } from "./harness.ts";
import type { Harness } from "./harness.ts";
import { MAX_FRAME, SCHEMA, UUID, parseFrame } from "./protocol.ts";
import type { Job, RunEvent } from "./protocol.ts";

interface Run {
  job: Job;
  controller: AbortController;
  cwd: string;
  nextSeq: number;
  pending: RunEvent[];
  turn?: Promise<void>;
  waiting?: { request: string; session: string };
  terminalSeq?: number;
  discarded: boolean;
}

interface Options {
  config: Config;
  harnesses: Harness[];
  concurrency: number;
  workDir: string;
  tempRoot?: string;
  signal: AbortSignal;
}

export class BridgeClient {
  private readonly instance = randomUUID();
  private readonly runs = new Map<string, Run>();
  private socket?: WebSocket;
  private ready = false;
  private lastContact = performance.now();

  constructor(options: Options) {
    this.options = options;
  }

  private readonly options: Options;

  async start(): Promise<void> {
    const { signal } = this.options;
    const watchdog = setInterval(() => {
      if (performance.now() - this.lastContact < 75_000) return;
      for (const run of this.runs.values()) this.stop(run, "contact");
    }, 1000);
    let backoff = 500;
    try {
      while (!signal.aborted) {
        const { welcomed, code } = await this.connect();
        if (signal.aborted) break;
        if (code === 4401) throw new Error("The bridge credential was rejected. Enroll again.");
        if (code === 4409) throw new Error("Another process connected with this bridge enrollment.");
        if (code === 4400) throw new Error("The Demarly API rejected the bridge protocol.");
        if (welcomed) backoff = 500;
        await delay(backoff + Math.floor(Math.random() * 250), undefined, { signal }).catch(() => {});
        backoff = Math.min(15_000, backoff * 2);
      }
    } finally {
      clearInterval(watchdog);
      for (const run of this.runs.values()) this.stop(run, "discard");
      await Promise.allSettled([...this.runs.values()].map((run) => run.turn));
    }
  }

  private connect(): Promise<{ welcomed: boolean; code: number }> {
    const { config, concurrency, harnesses, signal } = this.options;
    const url = new URL(config.websocket_path, config.api);
    url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
    const socket = new WebSocket(url, SCHEMA, {
      headers: { Authorization: `Bearer ${config.credential}` },
      followRedirects: false,
      handshakeTimeout: 10_000,
      maxPayload: MAX_FRAME,
      perMessageDeflate: false,
    });
    this.socket = socket;
    let welcomed = false;
    let denied = false;
    let heartbeat: NodeJS.Timeout | undefined;
    const terminate = () => socket.terminate();
    const welcomeTimeout = setTimeout(terminate, 15_000);
    signal.addEventListener("abort", terminate, { once: true });
    socket.on("error", () => {});
    socket.on("unexpected-response", (_request, response) => {
      denied = response.statusCode === 401 || response.statusCode === 403;
      response.resume();
      terminate();
    });
    socket.on("open", () => this.send({
      type: "hello", instance_id: this.instance, concurrency,
      harnesses: harnesses.map(({ kind, version }) => ({ kind, version })),
    }));
    const beat = () => {
      if (performance.now() - this.lastContact > 40_000) {
        terminate();
        return;
      }
      this.send({
        type: "heartbeat",
        runs: [...this.runs].filter(([, run]) => !run.terminalSeq && !run.discarded).map(([id]) => id),
      });
    };
    socket.on("message", (raw, binary) => {
      try {
        if (binary) throw new Error("Unexpected binary frame.");
        const message = parseFrame(raw.toString(), config.link_public_id);
        if (message.type === "welcome" && !welcomed) {
          welcomed = this.ready = true;
          this.lastContact = performance.now();
          clearTimeout(welcomeTimeout);
          for (const run of this.runs.values()) {
            for (const event of run.pending) this.send(event);
          }
          beat();
          heartbeat = setInterval(beat, message.heartbeat_seconds * 1000);
        } else if (welcomed && message.type === "heartbeat") {
          this.lastContact = performance.now();
        } else if (welcomed && message.type === "job") {
          this.accept(message);
        } else if (welcomed && "run_id" in message) {
          const run = this.runs.get(message.run_id);
          if (!run) return;
          if (message.type === "ack") {
            run.pending = run.pending.filter((event) => event.seq > message.seq);
            if (run.terminalSeq && message.seq >= run.terminalSeq) this.runs.delete(message.run_id);
          } else if (message.type === "clarify") {
            const waiting = run.waiting;
            if (!waiting || waiting.request !== message.request_id || run.controller.signal.aborted) return;
            run.waiting = undefined;
            this.begin(run, message.answer, waiting);
          } else {
            this.stop(run, message.type === "stop" ? "user" : "discard");
          }
        } else {
          throw new Error("Unexpected protocol message.");
        }
      } catch {
        terminate();
      }
    });
    return new Promise((resolve) => {
      socket.on("close", (code) => {
        clearTimeout(welcomeTimeout);
        clearInterval(heartbeat);
        signal.removeEventListener("abort", terminate);
        this.ready = false;
        resolve({ welcomed, code: denied ? 4401 : code });
      });
      if (signal.aborted) terminate();
    });
  }

  private send(message: object): void {
    const socket = this.socket;
    if (socket?.readyState !== WebSocket.OPEN) return;
    socket.send(JSON.stringify({ schema: SCHEMA, ...message }), (error) => {
      if (error) socket.terminate();
    });
  }

  private emit(run: Run, event: string, data: Record<string, unknown> = {}): void {
    if (run.discarded || run.terminalSeq) return;
    if (run.pending.length >= 128 && (event === "message.delta" || event.startsWith("tool."))) return;
    const packet: RunEvent = { type: "event", run_id: run.job.run_id, seq: run.nextSeq++, event, data };
    if (["run.completed", "run.failed", "run.cancelled"].includes(event)) run.terminalSeq = packet.seq;
    run.pending.push(packet);
    if (this.ready) this.send(packet);
  }

  private accept(job: Job): void {
    if (this.runs.has(job.run_id)) return;
    const run: Run = {
      job, controller: new AbortController(), cwd: join(this.options.workDir, job.run_id),
      nextSeq: 1, pending: [], discarded: false,
    };
    this.runs.set(job.run_id, run);
    const occupied = [...this.runs.values()].filter((entry) => !entry.terminalSeq && !entry.discarded).length;
    if (occupied > this.options.concurrency) {
      this.emit(run, "run.failed", { error: "The local bridge is at its concurrency limit." });
      return;
    }
    this.begin(run, `${job.job.instructions}\n\n${job.job.input}`);
  }

  private begin(run: Run, prompt: string, waiting?: Run["waiting"]): void {
    const task = this.execute(run, prompt, waiting);
    run.turn = task;
    void task.finally(() => {
      if (run.turn === task) run.turn = undefined;
      if (run.discarded) this.runs.delete(run.job.run_id);
    });
  }

  private async execute(run: Run, prompt: string, waiting?: Run["waiting"]): Promise<void> {
    const harness = this.options.harnesses.find((candidate) => candidate.kind === run.job.harness);
    const signal = run.controller.signal;
    try {
      if (!harness) throw new Error("Harness is unavailable.");
      await mkdir(run.cwd, { recursive: true, mode: 0o700 });
      signal.throwIfAborted();
      this.emit(run, "run.started", waiting ? { request_id: waiting.request } : {});
      const turn = await runTurn(harness, {
        cwd: run.cwd, prompt, session: waiting?.session ?? run.job.job.session_id, signal,
        mcp: { url: new URL(run.job.mcp.path, this.options.config.api).href, token: run.job.mcp.token },
        tempRoot: this.options.tempRoot, emit: (kind, data) => this.emit(run, kind, data),
      });
      signal.throwIfAborted();
      const { output, session_id, usage, cost_usd } = turn;
      const metadata = { session_id, usage, cost_usd };
      if (turn.failed || !turn.finished) {
        this.emit(run, "run.failed", { ...metadata, error: "The local harness exited without a successful result." });
        return;
      }
      const clarify = /^DEMARLY_CLARIFY:\s*([\s\S]+)$/.exec(output.trim());
      if (clarify && session_id && UUID.test(session_id)) {
        run.waiting = { request: randomUUID(), session: session_id };
        this.emit(run, "clarify.requested", { request_id: run.waiting.request, question: clarify[1] });
      } else if (clarify) {
        this.emit(run, "run.failed", { ...metadata, error: "The harness asked a question without a resumable session." });
      } else {
        this.emit(run, "run.completed", { ...metadata, output });
      }
    } catch (error) {
      if (signal.aborted) {
        if (error === signal.reason || (error instanceof Error && error.name === "AbortError")) this.stopped(run);
        else console.error("Could not confirm a local harness stopped.");
      } else {
        this.emit(run, "run.failed", { error: "Could not run the local harness." });
      }
    }
  }

  private stop(run: Run, reason: "user" | "discard" | "contact"): void {
    if (reason === "discard") run.discarded = true;
    if (!run.terminalSeq && !run.controller.signal.aborted) {
      run.controller.abort(new Error(reason));
      if (!run.turn) this.stopped(run);
    }
    if (run.discarded && !run.turn) this.runs.delete(run.job.run_id);
  }

  private stopped(run: Run): void {
    if (run.controller.signal.reason?.message === "user") this.emit(run, "run.cancelled");
    else this.emit(run, "run.failed", { error: "The bridge lost contact with Demarly and stopped the harness." });
  }
}
