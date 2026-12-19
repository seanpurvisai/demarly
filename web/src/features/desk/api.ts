// Typed wrappers over the Desk routes and the router package's /orchestrator routes.
import { api } from "@/lib/api";
import type { Handoff } from "@/features/handoffs/types";

import type { Message, NeedsYou, OrchestratorSettings, OrchestratorSettingsPatch, ReviewRequest, RouteTest, Thread } from "./types";

export const deskPaths = {
  threads: (archived: "false" | "true" | "all" = "false") => `/desk/threads?archived=${archived}&limit=200`,
  thread: (id: string) => `/desk/threads/${encodeURIComponent(id)}`,
  messages: (id: string, after = 0) => `/desk/threads/${encodeURIComponent(id)}/messages?after=${after}&limit=1000`,
  events: (id: string) => `/desk/threads/${encodeURIComponent(id)}/events`,
  needsYou: "/needs-you",
  orchestratorSettings: "/orchestrator/settings",
} as const;

export const deskApi = {
  threads: (archived: "false" | "true" | "all" = "false") => api.get<Thread[]>(deskPaths.threads(archived)),
  createThread: (title = "") => api.post<Thread>("/desk/threads", { title }),
  updateThread: (id: string, body: { title?: string; archived?: boolean }) => api.patch<Thread>(deskPaths.thread(id), body),
  messages: (id: string, after = 0) => api.get<Message[]>(deskPaths.messages(id, after)),
  post: (id: string, text: string) => api.post<Message>(`${deskPaths.thread(id)}/messages`, { text }),
  review: (id: string, body: ReviewRequest) => api.post<Message>(`${deskPaths.thread(id)}/reviews`, body),
  needsYou: () => api.get<NeedsYou>(deskPaths.needsYou),
};

export const orchestratorApi = {
  settings: () => api.get<OrchestratorSettings>(deskPaths.orchestratorSettings),
  save: (body: OrchestratorSettingsPatch) => api.put<OrchestratorSettings>(deskPaths.orchestratorSettings, body),
  test: (message: string, threadId?: string) =>
    api.post<RouteTest>("/orchestrator/test", threadId ? { message, thread_id: threadId } : { message }),
  choose: (messageId: string, agentId: string) =>
    api.post<{ handoff?: Handoff; handoffs?: Handoff[] }>(`/orchestrator/choices/${encodeURIComponent(messageId)}`, { agent_id: agentId }),
};
