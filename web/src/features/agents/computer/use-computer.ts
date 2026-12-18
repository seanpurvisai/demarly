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
    let stopped = false;
    let controller: AbortController | null = null;
    const load = async () => {
      if (typeof document !== "undefined" && document.visibilityState === "hidden") return;
      controller?.abort();
      controller = new AbortController();
      try {
        const blob = await computerApi.screenshot(agentId, controller.signal);
        if (stopped) return;
        const next = URL.createObjectURL(blob);
        setUrl(next);
        if (current) URL.revokeObjectURL(current);
        current = next;
        setFailed(false);
      } catch {
        if (!stopped) setFailed(true);
      }
    };
    void load();
    const timer = setInterval(() => void load(), THUMBNAIL_SECONDS * 1000);
    return () => {
      stopped = true;
      clearInterval(timer);
      controller?.abort();
      if (current) URL.revokeObjectURL(current);
      setUrl(null);
    };
  }, [agentId, enabled]);

  return { url: enabled ? url : null, failed: enabled && failed };
}
