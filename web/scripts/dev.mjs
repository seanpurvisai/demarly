// Cross-platform launcher for `npm run dev` / `npm start`.
// Port comes from PORT (default 3100). Build output goes to NEXT_DIST_DIR (default .next),
// which next.config.ts reads. Works the same in PowerShell and Git Bash.
import { spawn } from "node:child_process";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const nextBin = require.resolve("next/dist/bin/next");

const mode = process.argv.includes("--start") ? "start" : "dev";
const port = process.env.PORT || "3100";
const extra = process.argv.slice(2).filter((a) => a !== "--start");

const child = spawn(process.execPath, [nextBin, mode, "--port", port, ...extra], {
  stdio: "inherit",
  env: process.env,
});

for (const sig of ["SIGINT", "SIGTERM"]) {
  process.on(sig, () => child.kill(sig));
}
child.on("exit", (code) => process.exit(code ?? 0));
