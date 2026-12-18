// The runtime service: accepts runs, keeps them durable, and answers the five command operations.
// Transport-free so tests drive it directly; server.js puts it behind a private local socket.

import { Journal } from "./journal.js";
import { MAX_EVENTS_PER_PAGE, PROTOCOL, RUNTIME_VERSION, RuntimeError, inputDigest, validatePayload } from "./protocol.js";

const TERMINAL = { result: "done", cancelled: "cancelled", failed: "failed" };

class Mutex {
  #tail = Promise.resolve();
  run(fn) {
    const next = this.#tail.then(fn, fn);
    this.#tail = next.catch(() => {});
    return next;
  }
}

export class RuntimeService {
  constructor({ stateDir, engine, maxActive = 1, agentId = null, configErrors = [], now = () => Date.now() }) {
    this.journal = new Journal(stateDir);
    this.engine = engine;
    this.maxActive = maxActive;
    this.agentId = agentId;
    this.configErrors = configErrors;
    this.now = now;
    this.runs = new Map(); // run_id -> {receipt, events, controller, done}
    this.draining = false;
    this.lock = new Mutex();
  }

  async open() {
    await this.journal.open();
    await this.engine.open?.();
    for (const { receipt, events } of await this.journal.loadAll()) {
      const run = { receipt, events, controller: null, done: null };
      this.runs.set(receipt.run_id, run);
      if (!this.#terminal(run)) {
        // The previous process died mid-run. The engine cannot resume a half-streamed model
        // turn, so end it in a recoverable terminal state the control plane can surface.
        await this.#append(run, "failed", "interrupted by a runtime restart");
      }
    }
    return this;
  }

  #terminal(run) {
    const last = run.events.at(-1);
    return last && TERMINAL[last.kind] ? TERMINAL[last.kind] : null;
  }

  #state(run) {
    return this.#terminal(run) ?? "running";
  }

  #active() {
    let n = 0;
    for (const run of this.runs.values()) if (!this.#terminal(run)) n += 1;
    return n;
  }

  async #append(run, kind, text, extra) {
    if (this.#terminal(run)) return false; // nothing is recorded after a terminal event
    const event = { seq: run.events.length + 1, kind, at: this.now() };
    if (text !== undefined && text !== null) event.text = String(text);
    if (kind === "result" && extra?.usage) event.usage = extra.usage;
    await this.journal.appendEvent(run.receipt.run_id, event);
    run.events.push(event);
    return true;
  }

  async handle(op, rawPayload) {
    const payload = validatePayload(op, rawPayload ?? {});
    switch (op) {
      case "health":
        return this.health();
      case "drain":
        this.draining = true;
        return { draining: true, active_runs: this.#active() };
      case "start_run":
        return this.lock.run(() => this.startRun(payload));
      case "read_run_events":
        return this.readRunEvents(payload);
      case "cancel_run":
        return this.lock.run(() => this.cancelRun(payload));
      default:
        throw new RuntimeError("unsupported_operation", "unknown operation");
    }
  }

  #readiness() {
    if (this.configErrors.length > 0) return { ok: false, code: "config_invalid", message: "runtime configuration is invalid" };
    return this.engine.available();
  }

  health() {
    const engine = this.#readiness();
    return {
      ready: engine.ok && !this.draining,
      protocol: PROTOCOL,
      runtime_version: RUNTIME_VERSION,
      engine: this.engine.name,
      agent_id: this.agentId,
      active_runs: this.#active(),
      models: this.engine.models?.() ?? [],
      ...(this.engine.modelMode ? { model_mode: this.engine.modelMode } : {}),
      ...(engine.ok ? {} : { reason: engine.code }),
    };
  }

  async startRun(p) {
    const digest = inputDigest(p.session_id, p.model_id, p.input);
    const existing = this.runs.get(p.run_id);
    if (existing) {
      if (existing.receipt.digest === null) {
        // Cancelled before it started: keep the tombstone, never start work.
        return { run_id: p.run_id, session_id: p.session_id };
      }
      if (existing.receipt.digest !== digest) throw new RuntimeError("run_conflict", "run ID reused with different input");
      return { run_id: existing.receipt.run_id, session_id: existing.receipt.session_id };
    }
    if (this.draining) throw new RuntimeError("runtime_draining", "runtime is draining and accepts no new runs");
    const engine = this.#readiness();
    if (!engine.ok) throw new RuntimeError(engine.code, engine.message, { retryable: engine.code === "engine_starting" });
    this.engine.accept?.(p); // e.g. model_not_allowed, before anything is recorded
    if (this.#active() >= this.maxActive) throw new RuntimeError("runtime_busy", "another run is active", { retryable: true });

    const receipt = {
      run_id: p.run_id,
      session_id: p.session_id,
      model_id: p.model_id,
      digest,
      engine: this.engine.name,
      created_at: this.now(),
    };
    await this.journal.writeReceipt(receipt, p.input); // durable before we acknowledge
    const run = { receipt, events: [], controller: new AbortController(), done: null };
    this.runs.set(p.run_id, run);
    run.done = this.#execute(run, p.input);
    return { run_id: p.run_id, session_id: p.session_id };
  }

  async #execute(run, input) {
    const { signal } = run.controller;
    const emit = (kind, text, extra) => this.lock.run(() => (signal.aborted ? false : this.#append(run, kind, text, extra)));
    try {
      await this.engine.run({ run: { ...run.receipt, input }, signal, emit });
      if (!signal.aborted && !this.#terminal(run)) await this.lock.run(() => this.#append(run, "failed", "engine ended without a result"));
    } catch (error) {
      if (signal.aborted) return;
      const code = error instanceof RuntimeError ? error.code : "engine_error";
      await this.lock.run(() => this.#append(run, "failed", code));
    }
  }

  readRunEvents(p) {
    const run = this.runs.get(p.run_id);
    if (!run) return { found: false, events: [], state: "unknown" };
    const events = run.events
      .filter((e) => e.seq > p.after_seq)
      .slice(0, MAX_EVENTS_PER_PAGE)
      .map((e) => {
        const out = { seq: e.seq, kind: e.kind };
        if (e.text !== undefined) out.text = e.text;
        if (e.usage !== undefined) out.usage = e.usage;
        return out;
      });
    return { found: true, events, state: this.#state(run) };
  }

  async cancelRun(p) {
    let run = this.runs.get(p.run_id);
    if (!run) {
      const receipt = { run_id: p.run_id, session_id: null, model_id: null, digest: null, created_at: this.now() };
      await this.journal.writeReceipt(receipt, null);
      run = { receipt, events: [], controller: null, done: null };
      this.runs.set(p.run_id, run);
      await this.#append(run, "cancelled", "cancelled before start");
      return { confirmed: true };
    }
    const state = this.#state(run);
    if (state === "cancelled") return { confirmed: true };
    if (state !== "running") return { confirmed: false };
    await this.#append(run, "cancelled", "cancelled on request");
    run.controller?.abort();
    return { confirmed: true };
  }

  async close() {
    for (const run of this.runs.values()) run.controller?.abort();
    await Promise.allSettled([...this.runs.values()].map((r) => r.done));
  }
}
