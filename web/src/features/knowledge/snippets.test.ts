import { describe, expect, it } from "vitest";

import { apiOrigin, buildAgentSnippets } from "./snippets";

describe("agent snippets", () => {
  it("serves the HTTP mirror from the API origin, not under /api", () => {
    expect(apiOrigin("http://localhost:8100/api/")).toBe("http://localhost:8100");
    const s = buildAgentSnippets("refund window", 5, "http://localhost:8100/api");
    expect(s.curl).toContain("http://localhost:8100/kb/l/<LINK_ID>/search?q=refund%20window&limit=5");
    expect(s.curl).toContain("Bearer <TOKEN>");
    expect(s.curl).not.toContain("/api/kb");
  });

  it("shows the kb_search tool call with the same query and limit", () => {
    const s = buildAgentSnippets("refund window", 5, "http://localhost:8100/api");
    expect(s.mcp.startsWith("kb_search(")).toBe(true);
    expect(JSON.parse(s.mcp.slice("kb_search(".length, -1))).toEqual({ query: "refund window", limit: 5 });
  });

  it("uses a sample query before anything is typed", () => {
    expect(buildAgentSnippets("  ", 8, "http://x/api").http).toContain("q=refund%20policy");
  });
});
