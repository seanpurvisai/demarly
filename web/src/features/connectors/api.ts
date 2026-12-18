// Typed wrappers over the connectors REST contract (API-wave1 §3). Paths are relative to the API base.
import { api } from "@/lib/api";

import type {
  AgentLink,
  Approval,
  Connection,
  ConnectResult,
  Grant,
  ProviderInfo,
  SetGrantBody,
  SetToolsBody,
  Tool,
  Toolkit,
} from "./types";

export function withQuery(path: string, params: Record<string, string | undefined>): string {
  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v) qs.set(k, v);
  const s = qs.toString();
  return s ? `${path}?${s}` : path;
}

export const paths = {
  provider: "/connectors/provider",
  toolkits: (q?: string) => withQuery("/connectors/toolkits", { q: q?.trim() || undefined }),
  connections: "/connectors/connections",
  tools: (id: string) => `/connectors/connections/${encodeURIComponent(id)}/tools`,
  grants: "/connectors/grants",
  links: "/links",
  approvals: (status?: string) => withQuery("/approvals", { status }),
} as const;

export const connectorsApi = {
  provider: () => api.get<ProviderInfo>(paths.provider),
  toolkits: (q?: string) => api.get<Toolkit[]>(paths.toolkits(q)),
  connections: () => api.get<Connection[]>(paths.connections),
  connect: (toolkit: string, returnUrl: string) =>
    api.post<ConnectResult>(paths.connections, { toolkit, return_url: returnUrl }),
  confirm: (id: string) => api.post<Connection>(`${paths.connections}/${encodeURIComponent(id)}/confirm`),
  disconnect: (id: string) => api.del(`${paths.connections}/${encodeURIComponent(id)}`),
  tools: (id: string) => api.get<Tool[]>(paths.tools(id)),
  setTools: (id: string, body: SetToolsBody) => api.put<Connection>(paths.tools(id), body),
  grants: () => api.get<Grant[]>(paths.grants),
  setGrant: (body: SetGrantBody) => api.put<Grant>(paths.grants, body),
  links: () => api.get<AgentLink[]>(paths.links),
  /** Moves a link whose stored policy is `allow` back to approval. Approval is the only choice offered. */
  requireApproval: (linkId: string) => api.patch<AgentLink>(`${paths.links}/${encodeURIComponent(linkId)}`, { write_policy: "require_approval" }),
  approvals: (status?: string) => api.get<Approval[]>(paths.approvals(status)),
  approval: (id: string) => api.get<Approval>(`/approvals/${encodeURIComponent(id)}`),
  approve: (id: string) => api.post<Approval>(`/approvals/${encodeURIComponent(id)}/approve`),
  reject: (id: string) => api.post<Approval>(`/approvals/${encodeURIComponent(id)}/reject`),
};
