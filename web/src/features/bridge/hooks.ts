"use client";
import { useCallback, useEffect, useState } from "react";
import { useSWRConfig } from "swr";

import { useApi } from "@/lib/swr";

import { BRIDGE_LINKS_KEY } from "./api";
import type { BridgeLink } from "./types";

/**
 * Bridge links with their live connection state. The API publishes no event when a bridge
 * connects, so views that wait on it poll (`refreshInterval` in ms).
 */
export function useBridgeLinks(refreshInterval?: number) {
  return useApi<{ links: BridgeLink[] }>(BRIDGE_LINKS_KEY, refreshInterval ? { refreshInterval } : undefined);
}

/** Refresh bridge links, links and agents together after a change. */
export function useRefreshBridge() {
  const { mutate } = useSWRConfig();
  return useCallback(
    () => mutate((key) => typeof key === "string" && (key.startsWith("/bridge") || key.startsWith("/agents") || key.startsWith("/links"))),
    [mutate],
  );
}

/** The current time, re-read every `everyMs` while `enabled`. */
export function useNow(everyMs = 1000, enabled = true): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!enabled) return;
    const tick = () => setNow(Date.now());
    const first = setTimeout(tick, 0); // catch up at once after being re-enabled
    const t = setInterval(tick, everyMs);
    return () => {
      clearTimeout(first);
      clearInterval(t);
    };
  }, [everyMs, enabled]);
  return now;
}
