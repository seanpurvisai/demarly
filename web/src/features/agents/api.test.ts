import { afterEach, describe, expect, it, vi } from "vitest";

import { API_BASE_URL } from "@/lib/api";

import { agentsApi } from "./api";

describe("agentsApi.clearPositions", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("sends DELETE /agents/positions and accepts the empty 204", async () => {
    const fetchMock = vi.fn(async () => new Response(null, { status: 204 }));
    vi.stubGlobal("fetch", fetchMock);
    await expect(agentsApi.clearPositions()).resolves.toBeUndefined();
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe(`${API_BASE_URL}/agents/positions`);
    expect(init.method).toBe("DELETE");
  });
});
