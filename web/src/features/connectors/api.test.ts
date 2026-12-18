import { afterEach, describe, expect, it, vi } from "vitest";

import { API_BASE_URL } from "@/lib/api";

import { connectorsApi } from "./api";

describe("connectorsApi.requireApproval", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("patches the link's write policy to require_approval", async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({ id: "l1", write_policy: "require_approval" }), { status: 200, headers: { "content-type": "application/json" } }));
    vi.stubGlobal("fetch", fetchMock);
    await connectorsApi.requireApproval("l1");
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe(`${API_BASE_URL}/links/l1`);
    expect(init.method).toBe("PATCH");
    expect(JSON.parse(String(init.body))).toEqual({ write_policy: "require_approval" });
  });
});
