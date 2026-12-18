import { afterEach, describe, expect, it, vi } from "vitest";

import { API_BASE_URL } from "@/lib/api";

import { agentsApi } from "./api";

function stub(status: number, body?: unknown) {
  const fetchMock = vi.fn(async () =>
    new Response(body === undefined ? null : JSON.stringify(body), { status, headers: { "content-type": "application/json" } }));
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}
function call(fetchMock: ReturnType<typeof stub>) {
  const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
  return { url, init, headers: new Headers(init.headers) };
}

describe("managed agents API", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("reads the options", async () => {
    const options = { enabled: true, models: [{ id: "demo-grok", label: "Demo Grok" }], colors: [{ id: "lime", label: "Lime" }], provider: "fake", size: "small", estimate_monthly_usd: 13.14 };
    const f = stub(200, options);
    await expect(agentsApi.managedOptions()).resolves.toEqual(options);
    expect(call(f).url).toBe(`${API_BASE_URL}/managed-agents/options`);
  });

  it("creates with the three fields and the caller's Idempotency-Key", async () => {
    const f = stub(202, { agent_id: "a1", operation_id: "o1" });
    await expect(agentsApi.createManaged({ name: "Scout", model_id: "demo-grok", color: "lime" }, "key-123")).resolves.toEqual({ agent_id: "a1", operation_id: "o1" });
    const { url, init, headers } = call(f);
    expect(url).toBe(`${API_BASE_URL}/managed-agents`);
    expect(init.method).toBe("POST");
    expect(headers.get("Idempotency-Key")).toBe("key-123");
    expect(headers.get("Content-Type")).toBe("application/json");
    expect(JSON.parse(init.body as string)).toEqual({ name: "Scout", model_id: "demo-grok", color: "lime" });
  });

  it("patches a partial update", async () => {
    const f = stub(200, { id: "a1" });
    await agentsApi.updateManaged("a1", { color: "coral" });
    const { url, init } = call(f);
    expect(url).toBe(`${API_BASE_URL}/managed-agents/a1`);
    expect(init.method).toBe("PATCH");
    expect(JSON.parse(init.body as string)).toEqual({ color: "coral" });
  });

  it("posts each runtime action to its own route", async () => {
    for (const action of ["start", "stop", "restart", "retry"] as const) {
      const f = stub(202, { agent_id: "a1", operation_id: `op-${action}` });
      await expect(agentsApi.managedAction("a1", action)).resolves.toEqual({ agent_id: "a1", operation_id: `op-${action}` });
      const { url, init } = call(f);
      expect(url).toBe(`${API_BASE_URL}/managed-agents/a1/${action}`);
      expect(init.method).toBe("POST");
    }
  });

  it("deletes and reads an operation", async () => {
    const f = stub(202, { agent_id: "a1", operation_id: "o9" });
    await expect(agentsApi.deleteManaged("a1")).resolves.toEqual({ agent_id: "a1", operation_id: "o9" });
    expect(call(f).init.method).toBe("DELETE");
    expect(call(f).url).toBe(`${API_BASE_URL}/managed-agents/a1`);

    const operation = { agent_id: "a1", operation_id: "o9", action: "delete", state: "pending", error_code: null, retryable: false };
    const g = stub(200, operation);
    await expect(agentsApi.managedOperation("o9")).resolves.toEqual(operation);
    expect(call(g).url).toBe(`${API_BASE_URL}/managed-agents/operations/o9`);
  });
});
