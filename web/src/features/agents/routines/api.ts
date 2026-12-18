import { api } from "@/lib/api";

import type { Routine, RoutineInput } from "./types";

export const routinesApi = {
  list: (agentId: string) => api.get<Routine[]>(`/agents/${agentId}/routines`),
  create: (agentId: string, input: RoutineInput & { enabled?: boolean }) =>
    api.post<Routine>(`/agents/${agentId}/routines`, input),
  update: (id: string, patch: Partial<RoutineInput>) => api.patch<Routine>(`/routines/${id}`, patch),
  remove: (id: string) => api.del(`/routines/${id}`),
  runNow: (id: string) => api.post<Routine>(`/routines/${id}/run`),
  setEnabled: (id: string, enabled: boolean) => api.post<Routine>(`/routines/${id}/${enabled ? "enable" : "pause"}`),
};
