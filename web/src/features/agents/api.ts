// Typed wrappers over the agents REST contract (docs/build/API-wave1.md §1).
import { api } from "@/lib/api";

import type {
  AdapterInfo,
  ActivityPage,
  Agent,
  AgentCreate,
  AgentPatch,
  ConnectAttempt,
  ConnectCreate,
  Link,
  LinkCreate,
  ManagedAction,
  ManagedCreate,
  ManagedOperation,
  ManagedOperationRef,
  ManagedOptions,
  ManagedPatch,
  LinkPatch,
  LinkSetup,
  MintedToken,
  TestResult,
  Token,
  VerifyResult,
} from "./types";

export const agentsApi = {
  listAgents: () => api.get<Agent[]>("/agents"),
  getAgent: (id: string) => api.get<Agent>(`/agents/${id}`),
  createAgent: (body: AgentCreate) => api.post<Agent>("/agents", body),
  updateAgent: (id: string, body: AgentPatch) => api.patch<Agent>(`/agents/${id}`, body),
  deleteAgent: (id: string) => api.del(`/agents/${id}`),
  pauseAgent: (id: string) => api.post<Agent>(`/agents/${id}/pause`),
  resumeAgent: (id: string) => api.post<Agent>(`/agents/${id}/resume`),
  testAgent: (id: string) => api.post<TestResult>(`/agents/${id}/test`),
  savePositions: (positions: Record<string, { x: number; y: number }>) => api.put<void>("/agents/positions", { positions }),
  /** Forgets every saved card position, so the map falls back to its automatic layout. */
  clearPositions: () => api.del<void>("/agents/positions"),

  listLinks: () => api.get<Link[]>("/links"),
  getLink: (id: string) => api.get<Link>(`/links/${id}`),
  createLink: (body: LinkCreate) => api.post<Link>("/links", body),
  updateLink: (id: string, body: LinkPatch) => api.patch<Link>(`/links/${id}`, body),
  deleteLink: (id: string) => api.del(`/links/${id}`),
  listTokens: (linkId: string) => api.get<Token[]>(`/links/${linkId}/tokens`),
  mintToken: (linkId: string, body: { name: string; scopes?: string[]; ttl_days?: number | null }) =>
    api.post<MintedToken>(`/links/${linkId}/tokens`, body),
  revokeToken: (linkId: string, tokenId: string) => api.del(`/links/${linkId}/tokens/${tokenId}`),
  linkSetup: (linkId: string) => api.get<LinkSetup>(`/links/${linkId}/setup`),
  verifyLink: (linkId: string) => api.post<VerifyResult>(`/links/${linkId}/verify`),

  createAttempt: (body: ConnectCreate) => api.post<ConnectAttempt>("/connect-attempts", body),
  listAttempts: () => api.get<ConnectAttempt[]>("/connect-attempts"),
  getAttempt: (id: string) => api.get<ConnectAttempt>(`/connect-attempts/${id}`),
  getAutomaticChecking: (id: string) => api.get<ConnectAttempt>(`/agents/${id}/automatic-checking`),
  cancelAttempt: (id: string) => api.post<ConnectAttempt>(`/connect-attempts/${id}/cancel`),
  /** Grok Bot routine webhook: stores it and sends the verify request (Save and test). */
  testWake: (id: string, body: { url: string; key: string }) => api.post<ConnectAttempt>(`/connect-attempts/${id}/wake`, body),
  /** VPS tiles: a fresh one-time pairing code (and setup message) for the same attempt. */
  newVpsCode: (linkId: string) => api.post<unknown>(`/vps/links/${linkId}/repair`),

  // ---- managed (Boat) agents. Owner-only; create is idempotent on the key the caller keeps. ----
  managedOptions: () => api.get<ManagedOptions>("/managed-agents/options"),
  /** `idempotencyKey` must stay the same for a retry of the same input after an unanswered request. */
  createManaged: (body: ManagedCreate, idempotencyKey: string) =>
    api.post<ManagedOperationRef>("/managed-agents", body, { headers: { "Idempotency-Key": idempotencyKey } }),
  updateManaged: (id: string, body: ManagedPatch) => api.patch<Agent>(`/managed-agents/${id}`, body),
  managedAction: (id: string, action: ManagedAction) => api.post<ManagedOperationRef>(`/managed-agents/${id}/${action}`),
  deleteManaged: (id: string) => api.del<ManagedOperationRef>(`/managed-agents/${id}`),
  managedOperation: (operationId: string) => api.get<ManagedOperation>(`/managed-agents/operations/${operationId}`),

  listAdapters: () => api.get<AdapterInfo[]>("/adapters"),
  activity: (query: { before?: number; limit?: number }) => api.get<ActivityPage>("/activity", { query }),
};
