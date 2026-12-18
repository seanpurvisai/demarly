import { afterEach, describe, expect, it, vi } from "vitest";

import { api, API_BASE_URL, ApiError, apiErrorFromBody, apiUrl, isApiError, parseApiError } from "@/lib/api";

describe("apiUrl", () => {
  it("joins the base and path and drops empty query values", () => {
    expect(apiUrl("/agents")).toBe(`${API_BASE_URL}/agents`);
    expect(apiUrl("agents")).toBe(`${API_BASE_URL}/agents`);
    expect(apiUrl("/agents", { q: "claude code", limit: 5, cursor: null, x: undefined })).toBe(
      `${API_BASE_URL}/agents?q=claude+code&limit=5`,
    );
    expect(apiUrl("/x", { tag: ["a", "b"] })).toBe(`${API_BASE_URL}/x?tag=a&tag=b`);
  });

  it("refuses full URLs", () => {
    expect(() => apiUrl("https://evil.example/x")).toThrow();
  });
});

describe("apiErrorFromBody", () => {
  it("reads the API error envelope", () => {
    const e = apiErrorFromBody(409, {
      error: { code: "handoff_busy", message: "This agent already has an active handoff.", details: { handoff: "ho_1" } },
    });
    expect(e).toBeInstanceOf(ApiError);
    expect(e.status).toBe(409);
    expect(e.code).toBe("handoff_busy");
    expect(e.message).toBe("This agent already has an active handoff.");
    expect(e.details).toEqual({ handoff: "ho_1" });
  });

  it("falls back to status messages when fields are missing", () => {
    const e = apiErrorFromBody(404, { error: {} });
    expect(e.code).toBe("http_404");
    expect(e.message).toBe("Not found.");
  });

  it("understands FastAPI's detail shape", () => {
    const e = apiErrorFromBody(422, { detail: [{ loc: ["body", "name"], msg: "Field required" }] });
    expect(e.code).toBe("validation_error");
    expect(e.message).toBe("Some fields need attention.");
    expect(Array.isArray(e.details)).toBe(true);
    expect(apiErrorFromBody(401, { detail: "Token expired" }).message).toBe("Token expired");
  });

  it("uses short plain text but never an HTML error page", () => {
    expect(apiErrorFromBody(500, "database is down").message).toBe("database is down");
    expect(apiErrorFromBody(502, "<html><body>Bad gateway</body></html>").message).toBe("The API is not responding.");
  });
});

describe("parseApiError", () => {
  it("parses a JSON Response", async () => {
    const res = new Response(JSON.stringify({ error: { code: "not_found", message: "No such agent." } }), {
      status: 404,
      headers: { "content-type": "application/json" },
    });
    const e = await parseApiError(res);
    expect(e.status).toBe(404);
    expect(e.code).toBe("not_found");
    expect(e.isNotFound).toBe(true);
  });

  it("handles an empty body", async () => {
    const e = await parseApiError(new Response(null, { status: 503 }));
    expect(e.code).toBe("http_503");
    expect(e.message).toBe("The API is not available right now.");
  });
});

describe("api client", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("returns parsed JSON and sends JSON bodies", async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({ id: "agt_1" }), { status: 201, headers: { "content-type": "application/json" } }));
    vi.stubGlobal("fetch", fetchMock);
    const out = await api.post<{ id: string }>("/agents", { name: "Muse" });
    expect(out).toEqual({ id: "agt_1" });
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe(`${API_BASE_URL}/agents`);
    expect(init.method).toBe("POST");
    expect(init.body).toBe(JSON.stringify({ name: "Muse" }));
    expect(new Headers(init.headers).get("content-type")).toBe("application/json");
  });

  it("returns undefined for 204", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(null, { status: 204 })));
    await expect(api.del("/agents/agt_1")).resolves.toBeUndefined();
  });

  it("throws ApiError with the API's code", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(JSON.stringify({ error: { code: "forbidden_scope", message: "Missing kb:write." } }), { status: 403 })),
    );
    const err = await api.get("/knowledge").catch((e: unknown) => e);
    expect(isApiError(err, "forbidden_scope")).toBe(true);
    expect((err as ApiError).status).toBe(403);
  });

  it("turns a failed fetch into a network ApiError", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => Promise.reject(new TypeError("fetch failed"))));
    const err = (await api.get("/me").catch((e: unknown) => e)) as ApiError;
    expect(err).toBeInstanceOf(ApiError);
    expect(err.status).toBe(0);
    expect(err.code).toBe("network_error");
    expect(err.isNetwork).toBe(true);
  });
});
