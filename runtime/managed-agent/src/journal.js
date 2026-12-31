// Durable run journal. One directory per run, named by the SHA-256 of the run ID so no caller
// value ever becomes a path component:
//
//   <stateDir>/runs/<sha256(run_id)>/receipt.json   written atomically and fsynced before ack
//   <stateDir>/runs/<sha256(run_id)>/events.jsonl   one fsynced JSON line per event
//
// The receipt holds IDs, the model and an input digest. The input itself lives in input.txt
// (mode 0600) so the engine can resume or audit it; it is never logged.

import { createHash } from "node:crypto";
import { promises as fs, constants as fsc } from "node:fs";
import path from "node:path";

const FILE_MODE = 0o600;
const DIR_MODE = 0o700;

export function runKey(runId) {
  return createHash("sha256").update(runId, "utf8").digest("hex");
}

async function fsyncDir(dir) {
  if (process.platform === "win32") return; // directories cannot be opened for fsync on Windows
  const handle = await fs.open(dir, fsc.O_RDONLY);
  try {
    await handle.sync();
  } finally {
    await handle.close();
  }
}

export async function writeFileDurable(file, data) {
  const tmp = `${file}.${process.pid}.tmp`;
  const handle = await fs.open(tmp, "w", FILE_MODE);
  try {
    await handle.writeFile(data);
    await handle.sync();
  } finally {
    await handle.close();
  }
  await fs.rename(tmp, file);
  await fsyncDir(path.dirname(file));
}

export class Journal {
  constructor(stateDir) {
    this.sizes = new Map();
    this.root = path.join(stateDir, "runs");
  }

  async open() {
    await fs.mkdir(this.root, { recursive: true, mode: DIR_MODE });
  }

  dir(runId) {
    return path.join(this.root, runKey(runId));
  }

  async writeReceipt(receipt, input) {
    const dir = this.dir(receipt.run_id);
    await fs.mkdir(dir, { recursive: true, mode: DIR_MODE });
    if (input !== null && input !== undefined) await writeFileDurable(path.join(dir, "input.txt"), input);
    await writeFileDurable(path.join(dir, "receipt.json"), JSON.stringify(receipt));
    await fsyncDir(this.root);
  }

  async appendEvent(runId, event) {
    const dir = this.dir(runId);
    const flags = fsc.O_WRONLY | fsc.O_APPEND | (event.seq === 1 ? fsc.O_CREAT : 0);
    const handle = await fs.open(path.join(dir, "events.jsonl"), flags, FILE_MODE);
    try {
      const size = (await handle.stat()).size;
      if (size !== (this.sizes.get(runId) ?? 0)) throw new Error("journal size changed");
      const line = JSON.stringify(event) + "\n";
      await handle.appendFile(line);
      await handle.sync();
      if (event.seq === 1) await fsyncDir(dir);
      this.sizes.set(runId, size + Buffer.byteLength(line));
    } finally {
      await handle.close();
    }
  }

  async readInput(runId) {
    try {
      return await fs.readFile(path.join(this.dir(runId), "input.txt"), "utf8");
    } catch {
      return null;
    }
  }

  async loadAll() {
    const runs = [];
    const entries = await fs.readdir(this.root, { withFileTypes: true });
    for (const entry of entries) {
      if (!/^[0-9a-f]{64}$/.test(entry.name)) continue;
      const dir = path.join(this.root, entry.name);
      const file = path.join(dir, "events.jsonl");
      const data = await readOptional(path.join(dir, "receipt.json"));
      if (!data) {
        if (await readOptional(file)) throw new Error("missing run receipt");
        continue; // crash before receipt commit
      }
      const receipt = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(data));
      if (typeof receipt?.run_id !== "string" || runKey(receipt.run_id) !== entry.name) {
        throw new Error("invalid run identity");
      }
      const valid = receipt.digest === null
        ? receipt.session_id === null && receipt.model_id === null
        : typeof receipt.digest === "string" && /^[0-9a-f]{64}$/.test(receipt.digest) &&
          typeof receipt.session_id === "string" && typeof receipt.model_id === "string";
      if (!valid) throw new Error("invalid run receipt");
      const bytes = await readOptional(file);
      const events = [];
      if (bytes) this.sizes.set(receipt.run_id, await replay(file, bytes, events, receipt.digest === null));
      runs.push({ receipt, events });
    }
    return runs;
  }
}

async function readOptional(file) {
  try {
    return await fs.readFile(file);
  } catch (error) {
    if (error.code === "ENOENT") return null;
    throw error;
  }
}

// Only an unfinished final JSON object can be discarded. Use byte offsets so a
// crash in a UTF-8 character cannot move the truncation into a complete line.
async function replay(file, bytes, events, tombstone) {
  let offset = 0;
  while (offset < bytes.length) {
    const end = bytes.indexOf(10, offset);
    const tail = end === -1;
    const line = bytes.subarray(offset, tail ? bytes.length : end);
    const decoder = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true });
    const text = decoder.decode(line, { stream: tail });
    if (events.length && events.at(-1).kind !== "assistant") throw new Error("event after terminal");
    let event;
    try {
      event = JSON.parse(text);
    } catch (error) {
      // V8 reports an incomplete token or the position where input ran out.
      const incomplete = /^(Unexpected end|Unterminated)/.test(error.message) ||
        error.message.includes(`at position ${text.length} (`);
      if (!tail || !text.startsWith("{") || !incomplete) throw error;
      return repair(file, bytes.length, offset);
    }
    decoder.decode(); // reject trailing partial UTF-8 after a complete object
    if (event?.seq !== events.length + 1 || !["assistant", "result", "failed", "cancelled"].includes(event.kind) ||
        (tombstone && event.kind !== "cancelled") || (event.text !== undefined && typeof event.text !== "string")) {
      throw new Error("invalid journal event");
    }
    events.push(event);
    if (tail) return repair(file, bytes.length, bytes.length);
    offset = end + 1;
  }
  return offset;
}

async function repair(file, size, keep) {
  const handle = await fs.open(file, "r+");
  try {
    if ((await handle.stat()).size !== size) throw new Error("journal size changed");
    if (keep === size) {
      const { bytesWritten } = await handle.write("\n", size);
      if (bytesWritten !== 1) throw new Error("short journal write");
    } else await handle.truncate(keep);
    await handle.sync();
    return keep === size ? size + 1 : keep;
  } finally {
    await handle.close();
  }
}
