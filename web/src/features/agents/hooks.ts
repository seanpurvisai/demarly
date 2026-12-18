"use client";
// SWR hooks for the agents feature. Reads share keys, so every view stays in step after a mutate().
import { useCallback } from "react";
import { useSWRConfig } from "swr";

import type { ApiError } from "@/lib/api";
import { useEventStream, type StreamEvent } from "@/lib/sse";
import { useApi } from "@/lib/swr";

import { refreshWhileSettingUp } from "./managed-model";
import type { AdapterInfo, Agent, Link, ManagedOptions, MeInfo, Token } from "./types";

/** Reads the roster. It re-asks every few seconds only while a managed agent is setting up or changing state. */
export function useAgents() {
  return useApi<Agent[]>("/agents", { refreshInterval: refreshWhileSettingUp });
}

export function useAgent(id: string | null) {
  return useApi<Agent>(id ? `/agents/${id}` : null, { refreshInterval: refreshWhileSettingUp });
}

/** What a new managed agent may be: models, colours, estimate. A missing feature (404) reads as disabled. */
export function useManagedOptions() {
  const result = useApi<ManagedOptions>("/managed-agents/options", { revalidateOnFocus: false });
  return { ...result, options: result.data?.enabled ? result.data : null };
}

export function useLinks() {
  return useApi<Link[]>("/links");
}

export function useLink(id: string | null, refreshInterval?: number) {
  return useApi<Link>(id ? `/links/${id}` : null, refreshInterval ? { refreshInterval } : undefined);
}

export function useLinkTokens(linkId: string | null) {
  return useApi<Token[]>(linkId ? `/links/${linkId}/tokens` : null);
}

export function useAdapters() {
  return useApi<AdapterInfo[]>("/adapters", { revalidateOnFocus: false });
}

export function useMeInfo() {
  return useApi<MeInfo>("/me", { revalidateOnFocus: false });
}

/** True for keys under /agents, /links or /managed-agents, so one call refreshes every view of them. */
export function isAgentsKey(key: unknown): boolean {
  return typeof key === "string" && (key.startsWith("/agents") || key.startsWith("/links") || key.startsWith("/managed-agents"));
}

/** Refresh agents and links after any change made here (or elsewhere in the app). */
export function useRefreshAgents() {
  const { mutate } = useSWRConfig();
  return useCallback(() => mutate(isAgentsKey), [mutate]);
}

/** Subscribe to /events and refresh on `agent` and `link` events. Mount once per view. */
export function useAgentEvents(enabled = true) {
  const refresh = useRefreshAgents();
  return useEventStream(
    "/events",
    (_e: StreamEvent) => {
      void refresh();
    },
    { enabled, events: ["agent", "link"] },
  );
}

export function isFeatureMissing(err: ApiError | undefined): boolean {
  return !!err && err.status === 404;
}
