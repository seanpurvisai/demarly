import assert from "node:assert/strict";
import { registerHooks } from "node:module";
import { test } from "node:test";

// The public router can run in Node with just the Cloudflare-only class stubbed out.
const containerModule = registerHooks({
  resolve(specifier, context, nextResolve) {
    if (specifier === "@cloudflare/containers") {
      return { url: "data:text/javascript,export class Container {}", shortCircuit: true };
    }
    return nextResolve(specifier, context);
  },
});
const { default: worker, ApiContainer } = await import("./worker.ts");
containerModule.deregister();

const echo = { API: { getByName: () => ({ fetch: (request) => request }) } };
const url = "https://demarly.example.test/api/auth/login";
const clientHeader = "X-Demarly-Client-IP";

test("the Worker replaces supplied client IP headers with the Cloudflare edge address", async () => {
  const request = new Request(url, {
    method: "POST",
    body: '{"password":"example"}',
    headers: [
      [clientHeader, "203.0.113.20"],
      [clientHeader.toLowerCase(), "203.0.113.21"],
      ["X-Forwarded-For", "203.0.113.22"],
      ["CF-Connecting-IP", "2001:db8::1"],
      ["Origin", "https://demarly.example.test"],
    ],
  });
  const forwarded = await worker.fetch(request, echo);
  assert.equal(forwarded.headers.get(clientHeader), "2001:db8::1");
  assert.equal(forwarded.headers.get("X-Forwarded-For"), null);
  assert.equal(forwarded.headers.get("Origin"), "https://demarly.example.test");
  assert.equal(forwarded.redirect, "manual");
  assert.deepEqual(await forwarded.json(), { password: "example" });
});

test("the Worker removes a supplied client IP header when the edge address is missing", async () => {
  const request = new Request(url, { headers: { [clientHeader]: "203.0.113.20" } });
  const forwarded = await worker.fetch(request, echo);
  assert.equal(forwarded.headers.has(clientHeader), false);
});

const boatSettings = {
  DEMARLY_BOAT_API_KEY: "test-boat-key",
  DEMARLY_BOAT_ORG: "test-org",
  DEMARLY_BOAT_SIZE: "small",
  DEMARLY_BOAT_NETWORK_JSON: '{"inbound":"boat-only"}',
  OPENROUTER_API_KEY: "test-openrouter-key",
};

function apiFixture(provider, bootMode) {
  const origin = "http://127.0.0.1:18787";
  const api = new ApiContainer();
  const runtime = { calls: [], bootMode };
  api.env = {
    PUBLIC_API_URL: origin,
    PUBLIC_WEB_URL: origin,
    MCP_ORIGINS: origin,
    STORAGE_BACKEND: "disk",
    DATABASE_URL: "postgresql://localhost/demarly_worker_test",
    SECRETS_KEY: "test-app-key",
    OWNER_PASSWORD_HASH: "test-password-hash",
    DEMARLY_MANAGED_AGENTS_PROVIDER: provider,
    DEMARLY_BOAT_LIVE: "1",
    ...boatSettings,
  };
  api.ctx = {
    container: { running: bootMode !== null, monitor: async () => {} },
    storage: {
      get: async () => runtime.bootMode,
      put: async (_key, value) => { runtime.bootMode = value; },
    },
  };
  api.getState = async () => ({ status: "healthy" });
  api.containerFetch = () => new Response("healthy");
  api.stop = async () => {
    runtime.calls.push("stop");
    api.ctx.container.running = false;
  };
  api.startAndWaitForPorts = async ({ startOptions: { envVars } }) => {
    runtime.calls.push("start");
    runtime.envVars = envVars;
    api.ctx.container.running = true;
  };
  const request = () => api.fetch(new Request(`${origin}/api/health`));
  return { request, runtime };
}

async function apiEnvironment(provider) {
  const { request, runtime } = apiFixture(provider, null);
  assert.equal((await request()).status, 200);
  return runtime.envVars;
}

test("the API container receives the Boat pilot settings only from the selected provider", async () => {
  const env = await apiEnvironment("boat");
  assert.equal(env.DEMARLY_MANAGED_AGENTS_PROVIDER, "boat");
  for (const [name, value] of Object.entries(boatSettings)) assert.equal(env[name], value);
  assert.equal(env.DEMARLY_BOAT_RELEASE_DIR, "/app/releases/managed-agent");
  assert.equal(env.DEMARLY_BOAT_LIVE, undefined);
  assert.equal(env.DATABASE_URL, "postgresql://localhost/demarly_worker_test");
});

test("the API container leaves credentials in Worker bindings with the feature off or simulated", async () => {
  for (const provider of [undefined, "fake"]) {
    const env = await apiEnvironment(provider);
    assert.equal(env.DEMARLY_MANAGED_AGENTS_PROVIDER, provider);
    for (const name of Object.keys(boatSettings)) assert.equal(env[name], undefined);
    assert.equal(env.DEMARLY_BOAT_RELEASE_DIR, undefined);
    assert.equal(env.DEMARLY_BOAT_LIVE, undefined);
  }
});

test("a running API with unknown startup settings restarts once when Boat is enabled", async () => {
  const { request, runtime } = apiFixture("boat", undefined);
  const responses = await Promise.all([request(), request()]);
  assert.ok(responses.every((response) => response.status === 200));
  assert.deepEqual(runtime.calls, ["stop", "start"]);
  assert.equal(runtime.bootMode, "boat");
  assert.equal(runtime.envVars.OPENROUTER_API_KEY, boatSettings.OPENROUTER_API_KEY);
  await request();
  assert.deepEqual(runtime.calls, ["stop", "start"]);
});

test("disabling Boat restarts the API without the managed-agent credentials", async () => {
  const { request, runtime } = apiFixture("disabled", "boat");
  assert.equal((await request()).status, 200);
  assert.deepEqual(runtime.calls, ["stop", "start"]);
  assert.equal(runtime.bootMode, "disabled");
  for (const name of Object.keys(boatSettings)) assert.equal(runtime.envVars[name], undefined);
});
