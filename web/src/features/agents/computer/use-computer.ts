"use client";
// Data hooks for the computer panel: the status (SWR) and a refreshing screenshot thumbnail.
import { useEffect, useState } from "react";

import { useApi } from "@/lib/swr";

import { computerApi, computerKey, type ComputerStatus } from "./api";
import { statusRefresh, THUMBNAIL_SECONDS } from "./model";

export function useComputer(agentId: string) {
  return useApi<ComputerStatus>(computerKey(agentId), { refreshInterval: (data) => statusRefresh(data) });
}

/**
 * An object URL for the latest frame, refreshed every few seconds while `enabled` and the tab is
 * visible. Old URLs are revoked. A failed frame keeps the previous one and reports `failed`.
 */
export function useThumbnail(agentId: string, enabled: boolean) {
  const [url, setUrl] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (!enabled) return;
    let current: string | null = null;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    const load = async () => {
      try {
        if (document.visibilityState === "hidden") return;
        const blob = await computerApi.screenshot(agentId, controller.signal);
        if (controller.signal.aborted) return;
        const next = URL.createObjectURL(blob);
        setUrl(next);
        if (current) URL.revokeObjectURL(current);
        current = next;
        setFailed(false);
      } catch {
        if (!controller.signal.aborted) setFailed(true);
      } finally {
        // Do not cancel a slow frame or run overlapping commands on the computer.
        if (!controller.signal.aborted) timer = setTimeout(load, THUMBNAIL_SECONDS * 1000);
      }
    };
    void load();
    return () => {
      clearTimeout(timer);
      controller.abort();
      if (current) URL.revokeObjectURL(current);
      setUrl(null);
    };
  }, [agentId, enabled]);

  return { url: enabled ? url : null, failed: enabled && failed };
}
