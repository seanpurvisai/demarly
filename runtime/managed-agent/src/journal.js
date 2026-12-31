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

// The old daemon wrote this exact event even for an interrupted cancellation
// tombstone. Preserve that outcome without accepting arbitrary tombstone failures.
function restartFailure(text, seq, allowEngineError = false) {
  const event = JSON.parse(text);
  const at = event?.at;
  const reason = allowEngineError && event?.text === "engine_error" ? "engine_error" : "interrupted by a runtime restart";
  if (!Number.isSafeInteger(at) || at < 0 ||
      text !== JSON.stringify({ seq, kind: "failed", at, text: reason })) {
    throw new Error("invalid restart failure");
  }
  return event;
}

const KINDS = ["assistant", "result", "failed", "cancelled"];

function usageNumber(value, cost, partial) {
  // Pi clamps token counts to finite nonnegative values. Only cost can be
  // negative or overflow during rounding (JSON.stringify writes null).
  // At most 17 significant digits, plus "-0." and five leading zeros.
  if (!value || value.length > 25 || (!cost && value.startsWith("-"))) return false;
  if (cost && (partial ? "null".startsWith(value) : value === "null")) return true;
  const matches = (candidate) => {
    const n = Number(candidate);
    if (!Number.isFinite(n)) return false;
    const written = JSON.stringify(n);
    return partial ? written.startsWith(value) : written === value;
  };
  if (matches(value)) return true;
  if (!partial) return false;

  // Only accept a prefix we can reproduce. Try the next digit (unless the
  // exponent has started) and the possible decimal scales of a JS number.
  const [digits, exponent] = value.split("e");
  const endings = exponent === undefined ? ["", ..."0123456789"] : [""];
  if (endings.some((d) => matches(digits + d))) return true;
  for (let e = -324; e <= 308; e++) {
    if (endings.some((d) => matches(`${digits}${d}e${e}`))) return true;
  }
  return false;
}

// Only a result may carry fields after the text. Accept prefixes of the usage
// object written by the engine, never an arbitrary extra field on a torn line.
function partialUsage(rest) {
  for (const key of [',"usage":{"input":', ',"output":', ',"total_tokens":', ',"cost_usd":']) {
    if (key.startsWith(rest)) return true;
    if (!rest.startsWith(key)) return false;
    rest = rest.slice(key.length);
    const end = rest.search(/[,}]/);
    const cost = key === ',"cost_usd":';
    if (end === -1) return usageNumber(rest, cost, true);
    if (!usageNumber(rest.slice(0, end), cost, false)) return false;
    rest = rest.slice(end);
    if (rest === "}") return key === ',"total_tokens":' || cost;
  }
  return false;
}

function tornEvent(text, error, seq, tombstone) {
  // V8 reports an incomplete token or the position where input ran out.
  const incomplete = /^(Unexpected end|Unterminated)/.test(error.message) ||
    error.message.includes(`at position ${text.length} (`);
  if (!incomplete || !text.startsWith("{")) return false;
  // Even a partial header must agree with the next event the writer could emit.
  const kinds = tombstone ? ["cancelled", "failed"] : KINDS;
  return kinds.some((kind) => {
    const header = `{"seq":${seq},"kind":"${kind}",`;
    if (header.startsWith(text)) return true;
    if (!text.startsWith(header)) return false;
    const rest = text.slice(header.length);
    if ('"at":'.startsWith(rest)) return true;
    const at = /^"at":(\d+)(,|$)/.exec(rest);
    if (at && !Number.isSafeInteger(Number(at[1]))) return false;
    if (at && !at[2]) return true;
    const field = at ? rest.slice(at[0].length) : rest;
    const start = '"text":"';
    if (start.startsWith(field)) return true;
    if (!field.startsWith(start)) return false;
    for (let i = start.length; i < field.length; i++) {
      if (field[i] === "\\") i++;
      else if (field[i] === '"') {
        return i === field.length - 1 || (kind === "result" && partialUsage(field.slice(i + 1)));
      }
    }
    return true;
  });
}

// Before 0.3.1 a restart appended its failure directly to a torn line. Each
// further restart stopped at that same line and wrote the same sequence again.
// Validate the entire suffix before atomically replacing it with the first failure.
async function recoverJoinedFailure(file, bytes, offset, split, events, tombstone, assistant = null) {
  const seq = events.length + 1;
  const lines = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true })
    .decode(bytes.subarray(offset + split)).split("\n");
  if (lines.at(-1) === "") lines.pop();
  // A complete assistant event missing only its newline was loaded once, so the
  // first restart failure has seq + 1. Later restarts could not read the joined line.
  // A short write in the old engine could append engine_error at the torn sequence.
  const failure = restartFailure(lines[0], assistant ? seq + 1 : seq, !tombstone && !assistant);
  for (const line of lines.slice(1)) restartFailure(line, seq);
  const prefix = assistant ? bytes.subarray(0, offset + split) : bytes.subarray(0, offset);
  const repaired = Buffer.concat([prefix, Buffer.from((assistant ? "\n" : "") + lines[0] + "\n")]);
  if ((await fs.stat(file)).size !== bytes.length) throw new Error("journal size changed");
  await writeFileDurable(file, repaired);
  if (assistant) events.push(assistant);
  events.push(failure);
  return repaired.length;
}

// Use byte offsets so a crash in a UTF-8 character cannot move the truncation
// into a complete line.
async function replay(file, bytes, events, tombstone) {
  let offset = 0;
  while (offset < bytes.length) {
    const end = bytes.indexOf(10, offset);
    const tail = end === -1;
    const line = bytes.subarray(offset, tail ? bytes.length : end);
    if (events.length && events.at(-1).kind !== "assistant") throw new Error("event after terminal");
    const seq = events.length + 1;
    const split = line.lastIndexOf('{"seq":');
    const joined = split > 0;
    const decoder = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true });
    const text = decoder.decode(joined ? line.subarray(0, split) : line, { stream: tail || joined });
    let event;
    try {
      event = JSON.parse(text);
    } catch (error) {
      if (!tornEvent(text, error, seq, tombstone)) throw error;
      if (joined) return recoverJoinedFailure(file, bytes, offset, split, events, tombstone);
      if (!tail) throw error;
      return repair(file, bytes.length, offset);
    }
    decoder.decode(); // reject trailing partial UTF-8 after a complete object
    if (joined) {
      if (tombstone || !Number.isSafeInteger(event?.at) || event.at < 0 || typeof event.text !== "string" ||
          text !== JSON.stringify({ seq, kind: "assistant", at: event.at, text: event.text })) {
        throw new Error("invalid joined event");
      }
      return recoverJoinedFailure(file, bytes, offset, split, events, tombstone, event);
    }
    if (event?.seq !== seq || !KINDS.includes(event.kind) ||
        (event.text !== undefined && typeof event.text !== "string")) {
      throw new Error("invalid journal event");
    }
    if (tombstone && event.kind !== "cancelled") restartFailure(text, seq);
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
