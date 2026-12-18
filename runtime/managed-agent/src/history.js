// Per-session conversation history kept on the VM, separate from the run journal:
//
//   <stateDir>/sessions/<sha256(session_id)>.json   {"v":1,"turns":[{"user","assistant","model","at"}]}
//
// Only completed turns are stored, as plain text, so a session can switch models: replay never
// depends on one provider's reasoning or signature fields. The file is bounded by turn count and
// bytes; the oldest turns are dropped first. It is written atomically (mode 0600) after the run's
// result event is durable.

import { createHash } from "node:crypto";
import { promises as fs } from "node:fs";
import path from "node:path";
import { writeFileDurable } from "./journal.js";

export class SessionHistory {
  constructor(stateDir, { maxTurns = 20, maxBytes = 256 * 1024 } = {}) {
    this.root = path.join(stateDir, "sessions");
    this.maxTurns = maxTurns;
    this.maxBytes = maxBytes;
    this.locks = new Map();
  }

  file(sessionId) {
    return path.join(this.root, createHash("sha256").update(sessionId, "utf8").digest("hex") + ".json");
  }

  // Serialise work per session so two runs in one session never interleave their history.
  async withSession(sessionId, fn) {
    const prev = this.locks.get(sessionId) ?? Promise.resolve();
    let release;
    const mine = new Promise((resolve) => (release = resolve));
    const tail = prev.then(() => mine);
    this.locks.set(sessionId, tail);
    await prev;
    try {
      return await fn();
    } finally {
      release();
      if (this.locks.get(sessionId) === tail) this.locks.delete(sessionId);
    }
  }

  async load(sessionId) {
    if (this.maxTurns === 0) return [];
    try {
      const data = JSON.parse(await fs.readFile(this.file(sessionId), "utf8"));
      if (data?.v !== 1 || !Array.isArray(data.turns)) return [];
      return data.turns.filter((t) => typeof t?.user === "string" && typeof t?.assistant === "string");
    } catch {
      return []; // missing or unreadable history starts a fresh conversation
    }
  }

  trim(turns) {
    let kept = turns.slice(-this.maxTurns);
    while (kept.length > 0 && Buffer.byteLength(JSON.stringify({ v: 1, turns: kept }), "utf8") > this.maxBytes) {
      kept = kept.slice(1);
    }
    return kept;
  }

  async append(sessionId, turn) {
    if (this.maxTurns === 0 || this.maxBytes === 0) return;
    const turns = this.trim([...(await this.load(sessionId)), turn]);
    await fs.mkdir(this.root, { recursive: true, mode: 0o700 });
    await writeFileDurable(this.file(sessionId), JSON.stringify({ v: 1, turns }));
  }
}
