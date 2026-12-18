#!/usr/bin/env node
import { join, resolve } from "node:path";
import { parseArgs } from "node:util";
import { BridgeClient } from "./client.ts";
import { configDirectory, enroll, readConfig } from "./config.ts";
import { detectHarnesses } from "./harness.ts";

const usage = `demarly-bridge enroll --api http://localhost:8100 --code <code>
demarly-bridge start [--work-dir <directory>] [--concurrency 1-8] [--fake]`;

async function main(): Promise<void> {
  const [command, ...args] = process.argv.slice(2);
  if (!command || command === "--help" || args.includes("--help")) {
    console.log(usage);
    return;
  }
  const options = parseArgs({
    args,
    options: {
      api: { type: "string", default: "http://localhost:8100" },
      code: { type: "string" },
      "config-dir": { type: "string" },
      "work-dir": { type: "string" },
      concurrency: { type: "string", default: "1" },
      fake: { type: "boolean" },
    },
  }).values;
  const directory = resolve(options["config-dir"] ?? configDirectory());
  if (command === "enroll") {
    if (!options.code) throw new Error("Pass the one-time code with --code.");
    await enroll(options.api, options.code, directory);
    console.log("Bridge enrolled. Run demarly-bridge start.");
    return;
  }
  if (command !== "start") throw new Error(usage);
  const concurrency = Number(options.concurrency);
  if (!Number.isInteger(concurrency) || concurrency < 1 || concurrency > 8) {
    throw new Error("Concurrency must be an integer from 1 to 8.");
  }
  const controller = new AbortController();
  const stop = () => controller.abort();
  process.once("SIGINT", stop);
  process.once("SIGTERM", stop);
  const config = await readConfig(directory);
  const harnesses = await detectHarnesses(Boolean(options.fake));
  console.log(`Bridge starting with ${harnesses.map(({ kind, version }) => `${kind} ${version}`).join(", ") || "no detected harnesses"}.`);
  try {
    await new BridgeClient({
      config, harnesses, concurrency, signal: controller.signal,
      workDir: resolve(options["work-dir"] ?? join(directory, "jobs")),
    }).start();
  } finally {
    process.removeListener("SIGINT", stop);
    process.removeListener("SIGTERM", stop);
  }
}

main().catch((error: unknown) => {
  console.error(error instanceof Error ? error.message : "Bridge failed.");
  process.exitCode = 1;
});
