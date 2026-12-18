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
    const handle = await fs.open(path.join(this.dir(runId), "events.jsonl"), "a", FILE_MODE);
    try {
      await handle.appendFile(JSON.stringify(event) + "\n");
      await handle.sync();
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

  // Load every run. A torn final line (crash mid-append) is dropped; earlier lines stay.
  async loadAll() {
    const runs = [];
    let entries = [];
    try {
      entries = await fs.readdir(this.root, { withFileTypes: true });
    } catch {
      return runs;
    }
    for (const entry of entries) {
      if (!entry.isDirectory() || !/^[0-9a-f]{64}$/.test(entry.name)) continue;
      const dir = path.join(this.root, entry.name);
      let receipt;
      try {
        receipt = JSON.parse(await fs.readFile(path.join(dir, "receipt.json"), "utf8"));
      } catch {
        continue; // receipt never committed: the run was never acknowledged
      }
      const events = [];
      try {
        const text = await fs.readFile(path.join(dir, "events.jsonl"), "utf8");
        for (const line of text.split("\n")) {
          if (!line) continue;
          try {
            const event = JSON.parse(line);
            if (Number.isSafeInteger(event.seq) && event.seq === events.length + 1) events.push(event);
          } catch {
            break;
          }
        }
      } catch {
        // no events yet
      }
      runs.push({ receipt, events });
    }
    return runs;
  }
}
