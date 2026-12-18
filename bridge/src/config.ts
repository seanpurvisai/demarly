import { randomUUID } from "node:crypto";
import { mkdir, readFile, rename, rm, writeFile } from "node:fs/promises";
import { homedir, platform } from "node:os";
import { dirname, join, resolve } from "node:path";

export interface Config {
  api: string;
  link_public_id: string;
  credential: string;
  websocket_path: string;
}

export function configDirectory(): string {
  if (platform() === "win32") {
    return join(process.env.LOCALAPPDATA ?? join(homedir(), "AppData", "Local"), "Demarly", "Bridge");
  }
  if (platform() === "darwin") {
    return join(homedir(), "Library", "Application Support", "Demarly", "Bridge");
  }
  return join(process.env.XDG_CONFIG_HOME ?? join(homedir(), ".config"), "demarly-bridge");
}

export function apiOrigin(value: string): string {
  const url = new URL(value);
  const loopback = ["127.0.0.1", "localhost", "[::1]"].includes(url.hostname);
  if ((url.protocol !== "https:" && !(url.protocol === "http:" && loopback))
      || url.username || url.password || url.search || url.hash || url.pathname !== "/") {
    throw new Error("The API must be an HTTPS origin or an HTTP loopback origin.");
  }
  return url.origin;
}

function validate(config: Config): Config {
  const api = apiOrigin(config.api);
  if (!/^lnk_[a-zA-Z0-9_-]+$/.test(config.link_public_id)
      || !/^dbr_[a-zA-Z0-9_-]+$/.test(config.credential)
      || config.websocket_path !== `/api/bridge/ws/${config.link_public_id}`) {
    throw new Error("Invalid bridge enrollment data.");
  }
  return { ...config, api };
}

export async function enroll(api: string, code: string, directory: string): Promise<void> {
  api = apiOrigin(api);
  await mkdir(directory, { recursive: true, mode: 0o700 });
  const response = await fetch(`${api}/api/bridge/enroll`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ code }),
    redirect: "error",
    signal: AbortSignal.timeout(15_000),
  });
  if (!response.ok) {
    throw new Error(`Enrollment was rejected (HTTP ${response.status}).`);
  }
  const config = validate({ ...(await response.json()), api });
  const path = resolve(directory, "enrollment.json");
  const temporary = join(dirname(path), `.${randomUUID()}.tmp`);
  try {
    await writeFile(temporary, JSON.stringify(config), { mode: 0o600, flag: "wx" });
    await rename(temporary, path);
  } finally {
    await rm(temporary, { force: true });
  }
}

export async function readConfig(directory: string): Promise<Config> {
  try {
    return validate(JSON.parse(await readFile(join(directory, "enrollment.json"), "utf8")));
  } catch {
    throw new Error("Could not read this bridge's enrollment. Run demarly-bridge enroll first.");
  }
}
