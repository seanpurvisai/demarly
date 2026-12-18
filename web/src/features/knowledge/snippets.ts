// What an agent types to reach the same results the retrieval test shows (docs/build/API-wave1.md §2).

export interface AgentSnippets {
  mcp: string;
  http: string;
  curl: string;
  mirrors: string;
}

/** `http://localhost:8100/api` -> `http://localhost:8100` (the HTTP mirror is mounted at the root, not under /api). */
export function apiOrigin(apiBase: string): string {
  return apiBase.replace(/\/+$/, "").replace(/\/api$/, "");
}

export function buildAgentSnippets(query: string, limit: number, apiBase: string): AgentSnippets {
  const q = query.trim() || "refund policy";
  const origin = apiOrigin(apiBase);
  const mirror = `${origin}/kb/l/<LINK_ID>`;
  const url = `${mirror}/search?q=${encodeURIComponent(q)}&limit=${limit}`;
  return {
    mcp: `kb_search(${JSON.stringify({ query: q, limit }, null, 2)})`,
    http: `GET ${url}\nAuthorization: Bearer <TOKEN>`,
    curl: `curl -H "Authorization: Bearer <TOKEN>" "${url}"`,
    mirrors: [
      `${mirror}/list`,
      `${mirror}/read?page=<PAGE_ID_OR_SLUG>`,
      `${mirror}/read?citation=SRC-07-P03`,
      `${mirror}/llms.txt`,
    ].join("\n"),
  };
}
