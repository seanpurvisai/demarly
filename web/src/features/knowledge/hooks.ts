"use client";
// SWR hooks for the knowledge feature. Reads go through `useApi`; mutations call `knowledgeApi`
// and then `refreshKnowledge()`.
import { useCallback, useEffect, useState } from "react";
import { useSWRConfig } from "swr";

import { useApi } from "@/lib/swr";

import { KB_PATHS } from "./api";
import type { KbRecord, KbStats, LogEntry, Page, PageSummary, Proposal, SearchResponse, Source } from "./types";

export const isActiveSource = (s: Source) => s.status === "pending" || s.status === "processing";

export function useTree() {
  return useApi<PageSummary[]>(KB_PATHS.tree);
}

export function useStats() {
  return useApi<KbStats>(KB_PATHS.stats);
}

/** Sources, newest first. Polls every few seconds while one is still being prepared, as a fallback for a dropped event stream. */
export function useSources() {
  return useApi<Source[]>(KB_PATHS.sources, {
    refreshInterval: (data) => (data?.some(isActiveSource) ? 4000 : 0),
  });
}

export function useSource(id: string | null) {
  return useApi<Source>(id ? KB_PATHS.source(id) : null, {
    refreshInterval: (data) => (data && isActiveSource(data) ? 4000 : 0),
  });
}

export function usePage(id: string | null) {
  return useApi<Page>(id ? KB_PATHS.page(id) : null);
}

export function useRecords(pageId: string | null) {
  return useApi<KbRecord[]>(pageId ? KB_PATHS.records(pageId) : null);
}

export function useProposals(status?: string) {
  return useApi<Proposal[]>(KB_PATHS.proposals(status));
}

/** How many proposals wait for review (0 while loading or when the feature is missing). */
export function usePendingProposalCount(): number {
  const { data } = useProposals("pending");
  return data?.length ?? 0;
}

export function useLog(limit = 100) {
  return useApi<LogEntry[]>(KB_PATHS.log(limit));
}

function useDebounced<T>(value: T, ms: number): T {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    if (ms <= 0) return;
    const t = setTimeout(() => setDebounced(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return ms <= 0 ? value : debounced;
}

/**
 * Search records (GET /knowledge/search). Exported for the Desk UI to reuse.
 *
 *   const { data, isLoading, error } = useKbSearch(text, { limit: 5 });
 *   data?.hits[0].citation_id   // "SRC-07-P03"
 *
 * An empty query fetches nothing. Typing is debounced (250 ms by default; pass 0 to run at once).
 */
export function useKbSearch(query: string, opts: { limit?: number; debounceMs?: number; enabled?: boolean } = {}) {
  const { limit = 8, debounceMs = 250, enabled = true } = opts;
  const settled = useDebounced(query.trim(), debounceMs);
  const q = enabled ? settled : "";
  const res = useApi<SearchResponse>(q ? `/knowledge/search?q=${encodeURIComponent(q)}&limit=${limit}` : null, {
    keepPreviousData: true,
    revalidateOnFocus: false,
  });
  return {
    ...res,
    /** The query the current data answers (trimmed, after the debounce). */
    query: q,
    /** True while the typed text is ahead of what was searched. */
    pending: enabled && query.trim() !== settled,
  };
}

/** Revalidate everything a change in knowledge can touch. */
export function useRefreshKnowledge() {
  const { mutate } = useSWRConfig();
  return useCallback(
    (what: { pageId?: string; sources?: boolean; proposals?: boolean } = {}) => {
      void mutate(KB_PATHS.tree);
      void mutate(KB_PATHS.graph);
      void mutate(KB_PATHS.stats);
      if (what.sources !== false) void mutate(KB_PATHS.sources);
      if (what.pageId) {
        void mutate(KB_PATHS.page(what.pageId));
        void mutate(KB_PATHS.records(what.pageId));
      }
      if (what.proposals) {
        void mutate((key) => typeof key === "string" && key.startsWith("/knowledge/proposals"));
      }
      void mutate((key) => typeof key === "string" && key.startsWith("/knowledge/log"));
      void mutate((key) => typeof key === "string" && key.startsWith("/knowledge/search"));
    },
    [mutate],
  );
}

