import { Container } from "@cloudflare/containers";

const API_ROUTES = ["/api", "/mcp", "/oauth", "/.well-known", "/kb/l", "/releases/vps"];
const HEALTH_PATH = "/api/health";
const INSTANCE_NAME = "demarly-dev";
const CLIENT_IP_HEADER = "X-Demarly-Client-IP";
const MANAGED_AGENT_BOOT_MODE = "managed-agent-boot-mode";
const REQUIRED_API_SECRETS = ["DATABASE_URL", "SECRETS_KEY", "OWNER_PASSWORD_HASH"] as const;
const R2_SETTINGS = ["R2_BUCKET", "R2_ENDPOINT_URL", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY"] as const;
const OPTIONAL_SETTINGS = [
  "COMPOSIO_API_KEY",
  "ROUTER_MODEL_BASE_URL",
  "ROUTER_MODEL_API_KEY",
  "ROUTER_MODEL",
  "EMBEDDINGS_BASE_URL",
  "EMBEDDINGS_API_KEY",
  "EMBEDDINGS_MODEL",
  "DOORBELL_BACKEND",
  "DOORBELL_CF_ACCOUNT_ID",
  "DOORBELL_CF_API_TOKEN",
  "DOORBELL_CF_DOMAINS",
  "DOORBELL_MUSE_TARGET",
  "DEMARLY_MANAGED_AGENTS_PROVIDER",
] as const;
const BOAT_SETTINGS = [
  "DEMARLY_BOAT_API_KEY",
  "DEMARLY_BOAT_ORG",
  "DEMARLY_BOAT_SIZE",
  "DEMARLY_BOAT_NETWORK_JSON",
  "OPENROUTER_API_KEY",
] as const;

interface Env extends Partial<Record<
  typeof REQUIRED_API_SECRETS[number] | typeof R2_SETTINGS[number] | typeof OPTIONAL_SETTINGS[number]
    | typeof BOAT_SETTINGS[number],
  string
>> {
  API: DurableObjectNamespace<ApiContainer>;
  WEB: DurableObjectNamespace<WebContainer>;
  PUBLIC_API_URL: string;
  PUBLIC_WEB_URL: string;
  MCP_ORIGINS: string;
  STORAGE_BACKEND: string;
}

export class ApiContainer extends Container<Env> {
  defaultPort = 8100;
  pingEndpoint = "container/api/health";
  enableInternet = true;
  sleepAfter = "15m";
  private starting?: Promise<void>;
  private bootMode?: string;

  // The in-process job worker needs to keep running even before a connector attaches.
  override async onActivityExpired(): Promise<void> {}

  override async fetch(request: Request): Promise<Response> {
    const origin = new URL(this.env.PUBLIC_API_URL);
    const local = origin.protocol === "http:" && ["localhost", "127.0.0.1"].includes(origin.hostname);
    const useR2 = this.env.STORAGE_BACKEND === "r2";
    const required = useR2 ? [...REQUIRED_API_SECRETS, ...R2_SETTINGS] : REQUIRED_API_SECRETS;
    const missing = required.filter((name) => !this.env[name]?.trim());
    if (
      missing.length > 0 ||
      origin.origin !== this.env.PUBLIC_API_URL ||
      this.env.PUBLIC_WEB_URL !== this.env.PUBLIC_API_URL ||
      origin.hostname.endsWith(".replace-me.workers.dev") ||
      (!local && (origin.protocol !== "https:" || !useR2 || !this.env.R2_ENDPOINT_URL?.startsWith("https://")
        || this.env.R2_ENDPOINT_URL.includes("replace-me"))) ||
      (!useR2 && this.env.STORAGE_BACKEND !== "disk")
    ) {
      console.error("Invalid Demarly deployment configuration", { missing });
      return new Response("Demarly API is awaiting configuration.", { status: 503 });
    }

    const envVars: Record<string, string> = {
      AUTH_MODE: "password",
      TRUSTED_CLIENT_IP_HEADER: CLIENT_IP_HEADER,
      AUTO_MIGRATE: "true",
      JOBS_WORKER: "true",
      JOBS_CONCURRENCY: "2",
      ALLOW_LOCAL_AGENT_URLS: "false",
      PUBLIC_API_URL: this.env.PUBLIC_API_URL,
      PUBLIC_WEB_URL: this.env.PUBLIC_WEB_URL,
      WEB_ORIGINS: this.env.PUBLIC_WEB_URL,
      MCP_ORIGINS: this.env.MCP_ORIGINS,
      STORAGE_BACKEND: this.env.STORAGE_BACKEND,
    };
    const provider = this.env.DEMARLY_MANAGED_AGENTS_PROVIDER?.trim().toLowerCase() || "disabled";
    const useBoat = provider === "boat";
    if (useBoat) envVars.DEMARLY_BOAT_RELEASE_DIR = "/app/releases/managed-agent";
    for (const name of [...required, ...OPTIONAL_SETTINGS, ...(useBoat ? BOAT_SETTINGS : [])]) {
      const value = this.env[name];
      if (value) envVars[name] = value;
    }
    this.starting ??= this.ensureStarted(provider, envVars).finally(() => { this.starting = undefined; });
    await this.starting;
    // Use a fixed port. Preserve the request body, cookies, Origin and upgrade headers.
    return this.containerFetch(request, this.defaultPort);
  }

  private async ensureStarted(provider: string, envVars: Record<string, string>): Promise<void> {
    this.bootMode ??= await this.ctx.storage.get<string>(MANAGED_AGENT_BOOT_MODE) ?? "disabled";
    const container = this.ctx.container;
    // An image rollout can retain the previous start environment. Apply mode changes at the process boundary.
    if (container?.running && this.bootMode !== provider) {
      const stopped = container.monitor().catch(() => undefined);
      await this.stop();
      let timeout: ReturnType<typeof setTimeout> | null = null;
      try {
        await Promise.race([stopped, new Promise<void>((resolve) => { timeout = setTimeout(resolve, 12_000); })]);
      } finally {
        clearTimeout(timeout);
      }
      if (container.running) throw new Error("Demarly API container did not stop after its configuration changed.");
    }
    if (!this.ctx.container?.running || (await this.getState()).status !== "healthy") {
      // Boot migrations and Python feature discovery can exceed the SDK's 20-second port wait.
      await this.startAndWaitForPorts({
        ports: this.defaultPort,
        startOptions: { envVars },
        cancellationOptions: { instanceGetTimeoutMS: 60_000, portReadyTimeoutMS: 120_000 },
      });
      await this.ctx.storage.put(MANAGED_AGENT_BOOT_MODE, provider);
      this.bootMode = provider;
    }
  }
}

export class WebContainer extends Container<Env> {
  defaultPort = 3100;
  sleepAfter = "5m";
  enableInternet = false;

  override fetch(request: Request): Promise<Response> {
    return this.containerFetch(request, this.defaultPort);
  }
}

export default {
  fetch(request, env) {
    const { pathname, searchParams } = new URL(request.url);
    // The OAuth API redirects to the cockpit on the same path with only a consent ID or error.
    const isConsentPage = (request.method === "GET" || request.method === "HEAD")
      && pathname === "/oauth/authorize" && searchParams.size === 1
      && (searchParams.get("request")?.startsWith("oar_") || searchParams.has("error"));
    const isApi = !isConsentPage
      && API_ROUTES.some((base) => pathname === base || pathname.startsWith(`${base}/`));
    const upstream = isApi ? env.API : env.WEB;
    const forwarded = new Request(request, { redirect: "manual" });
    if (isApi) {
      // Only Cloudflare's edge value may populate the header trusted by the API.
      forwarded.headers.delete(CLIENT_IP_HEADER);
      forwarded.headers.delete("X-Forwarded-For");
      const clientIp = request.headers.get("CF-Connecting-IP");
      if (clientIp) forwarded.headers.set(CLIENT_IP_HEADER, clientIp);
    }
    return upstream.getByName(INSTANCE_NAME).fetch(forwarded);
  },

  async scheduled(_event, env) {
    // Wake the singleton after a crash or replacement and surface a failed probe in Workers Logs.
    const url = new URL(HEALTH_PATH, env.PUBLIC_API_URL);
    const response = await env.API.getByName(INSTANCE_NAME).fetch(url);
    await response.body?.cancel();
    if (!response.ok) throw new Error(`Demarly API health check returned ${response.status}`);
  },
} satisfies ExportedHandler<Env>;
