#!/usr/bin/env node
// Build the pinned release tarball Demarly uploads during `prepare`:
//   dist/demarly-agent-<version>.tar.gz and dist/demarly-agent-<version>.sha256
//
// The tarball is self-contained: production dependencies are installed into a staging copy with
// `npm ci --omit=dev --ignore-scripts` from package-lock.json (exact versions and integrity
// hashes, no lifecycle scripts, no native addons), so the VM needs neither npm nor registry egress.
// The npm cache is repo-local (.npm-cache). Uses the system `tar` (bsdtar on Windows, GNU tar on Linux).

import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { cpSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const { version } = JSON.parse(readFileSync(path.join(root, "package.json"), "utf8"));
const dist = path.join(root, "dist");
const stage = path.join(dist, `stage-${version}`);
rmSync(stage, { recursive: true, force: true });
mkdirSync(stage, { recursive: true });
for (const item of ["bin", "src", "deploy", "package.json", "package-lock.json", "README.md"]) {
  cpSync(path.join(root, item), path.join(stage, item), { recursive: true });
}

// `npm run pack:release` sets npm_execpath to npm's CLI script, so no shell is needed.
const npmCli = process.env.npm_execpath;
if (!npmCli) {
  console.error("run this through `npm run pack:release`");
  process.exit(64);
}
const npm = spawnSync(
  process.execPath,
  [npmCli, "ci", "--omit=dev", "--ignore-scripts", "--no-audit", "--no-fund", "--cache", path.join(root, ".npm-cache")],
  { cwd: stage, stdio: "inherit", env: { ...process.env, npm_config_update_notifier: "false" } },
);
if (npm.status !== 0) process.exit(npm.status ?? 1);

const name = `demarly-agent-${version}.tar.gz`;
const out = path.join(dist, name);
const tar = spawnSync("tar", ["-czf", `../${name}`, "bin", "src", "deploy", "node_modules", "package.json", "package-lock.json", "README.md"], {
  cwd: stage,
  stdio: "inherit",
});
if (tar.status !== 0) process.exit(tar.status ?? 1);
rmSync(stage, { recursive: true, force: true });
const digest = createHash("sha256").update(readFileSync(out)).digest("hex");
writeFileSync(path.join(dist, `demarly-agent-${version}.sha256`), `${digest}  ${name}\n`);
console.log(`${name} ${digest}`);
