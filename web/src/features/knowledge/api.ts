// Typed wrappers over the knowledge REST routes (docs/build/API-wave1.md §2).
import { api, apiUrl, upload, type UploadProgress } from "@/lib/api";

import type {
  KbRecord,
  KbStats,
  LogEntry,
  Page,
  PageCreateBody,
  PageSummary,
  PageUpdateBody,
  Proposal,
  SearchResponse,
  Source,
} from "./types";

export const KB_PATHS = {
  graph: "/knowledge/graph",
  tree: "/knowledge/tree",
  sources: "/knowledge/sources",
  stats: "/knowledge/stats",
  page: (id: string) => `/knowledge/pages/${encodeURIComponent(id)}`,
  records: (id: string) => `/knowledge/pages/${encodeURIComponent(id)}/records`,
  source: (id: string) => `/knowledge/sources/${encodeURIComponent(id)}`,
  proposals: (status?: string) => (status ? `/knowledge/proposals?status=${encodeURIComponent(status)}` : "/knowledge/proposals"),
  log: (limit: number) => `/knowledge/log?limit=${limit}`,
} as const;

export const knowledgeApi = {
  tree: () => api.get<PageSummary[]>(KB_PATHS.tree),
  stats: () => api.get<KbStats>(KB_PATHS.stats),
  sources: () => api.get<Source[]>(KB_PATHS.sources),
  getPage: (id: string) => api.get<Page>(KB_PATHS.page(id)),
  createPage: (body: PageCreateBody) => api.post<Page>("/knowledge/pages", body),
  updatePage: (id: string, body: PageUpdateBody) => api.put<Page>(KB_PATHS.page(id), body),
  deletePage: (id: string) => api.del(KB_PATHS.page(id)),
  records: (id: string) => api.get<KbRecord[]>(KB_PATHS.records(id)),
  createTextSource: (title: string, text: string) => api.post<Source[]>(KB_PATHS.sources, { title, text }),
  retrySource: (id: string) => api.post<Source>(`${KB_PATHS.source(id)}/retry`),
  deleteSource: (id: string) => api.del(KB_PATHS.source(id)),
  search: (q: string, limit = 8, signal?: AbortSignal) =>
    api.get<SearchResponse>("/knowledge/search", { query: { q, limit }, signal }),
  proposals: (status?: string) => api.get<Proposal[]>(KB_PATHS.proposals(status)),
  acceptProposal: (id: string) => api.post<Proposal>(`/knowledge/proposals/${encodeURIComponent(id)}/accept`),
  rejectProposal: (id: string) => api.post<Proposal>(`/knowledge/proposals/${encodeURIComponent(id)}/reject`),
  log: (limit = 100) => api.get<LogEntry[]>(KB_PATHS.log(limit)),
};

/** Upload one file as a source. The API takes the multipart field `files` and answers with `Source[]`. */
export function uploadSourceFile(file: File, opts: { onProgress?: (p: UploadProgress) => void; signal?: AbortSignal } = {}) {
  return upload<Source[]>(KB_PATHS.sources, file, { field: "files", ...opts });
}

/** Plain links the browser follows (the API streams the file with a download header). */
export const sourceDownloadUrl = (id: string) => apiUrl(`${KB_PATHS.source(id)}/download`);
export const exportAllUrl = () => apiUrl("/knowledge/export");

/** `pageHref(id, { tab: "records", record: "SRC-07-P03" })` -> "/knowledge/<id>?tab=records&record=SRC-07-P03". */
export function pageHref(id: string, opts: { tab?: "page" | "records" | "source" | "edit"; record?: string } = {}): string {
  const params = new URLSearchParams();
  if (opts.tab) params.set("tab", opts.tab);
  if (opts.record) params.set("record", opts.record);
  const qs = params.toString();
  return `/knowledge/${encodeURIComponent(id)}${qs ? `?${qs}` : ""}`;
}
