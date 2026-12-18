// Typed wrappers over the handoff routes (api/demarly/features/handoffs/router.py).
import { api } from "@/lib/api";

import type { Handoff, HandoffEvent, HandoffListQuery } from "./types";

export const handoffPaths = {
  list: (q: HandoffListQuery = {}) => {
    const p = new URLSearchParams();
    if (q.state) p.set("state", q.state);
    if (q.agent_id) p.set("agent_id", q.agent_id);
    if (q.thread_id) p.set("thread_id", q.thread_id);
    if (q.limit) p.set("limit", String(q.limit));
    const qs = p.toString();
    return `/handoffs${qs ? `?${qs}` : ""}`;
  },
  one: (id: string) => `/handoffs/${encodeURIComponent(id)}`,
  events: (id: string) => `/handoffs/${encodeURIComponent(id)}/events`,
  stream: (id: string) => `/handoffs/${encodeURIComponent(id)}/stream`,
} as const;

export const handoffsApi = {
  list: (q: HandoffListQuery = {}) => api.get<Handoff[]>(handoffPaths.list(q)),
  get: (id: string) => api.get<Handoff>(handoffPaths.one(id)),
  events: (id: string, after = 0) => api.get<HandoffEvent[]>(handoffPaths.events(id), { query: { after, limit: 2000 } }),
  cancel: (id: string) => api.post<Handoff>(`${handoffPaths.one(id)}/cancel`),
  answer: (id: string, text: string) => api.post<Handoff>(`${handoffPaths.one(id)}/answer`, { text }),
  followUp: (id: string, text: string) => api.post<Handoff>(`${handoffPaths.one(id)}/follow-up`, { text }),
  acknowledge: (id: string) => api.post<Handoff>(`${handoffPaths.one(id)}/acknowledge`),
};
