import { spawnSync } from "node:child_process";

const env = { ...process.env, WRANGLER_SEND_METRICS: "false", WRANGLER_LOG_PATH: ".wrangler/check.log" };
for (const args of [
  ["--test", "worker.test.mjs"],
  ["node_modules/typescript/bin/tsc", "--noEmit"],
  [
    "node_modules/wrangler/bin/wrangler.js",
    "deploy", "--dry-run", "--containers-rollout=none", "--outdir", ".wrangler/deploy-check",
  ],
]) {
  const result = spawnSync(process.execPath, args, { env, stdio: "inherit" });
  if (result.error) throw result.error;
  if (result.status !== 0) process.exit(result.status ?? 1);
}
