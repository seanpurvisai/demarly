"use client";
import { useApi } from "@/lib/swr";

import { isOpen } from "./schedule";
import type { Routine } from "./types";

/** An agent's routines. Re-reads quickly while a run is open so its outcome appears without a reload. */
export function useRoutines(agentId: string) {
  return useApi<Routine[]>(`/agents/${agentId}/routines`, {
    refreshInterval: (routines) => (routines?.some((r) => isOpen(r.last_status)) ? 3000 : 30_000),
  });
}
