// Typed wrappers over the OAuth consent and grant API (docs/build/OAUTH.md §4).
import { api } from "@/lib/api";

import type { OAuthDecision, OAuthDecisionResult, OAuthGrant, OAuthRequestView } from "./types";

export const oauthApi = {
  requestPath: (id: string) => `/oauth/requests/${encodeURIComponent(id)}`,
  getRequest: (id: string) => api.get<OAuthRequestView>(`/oauth/requests/${encodeURIComponent(id)}`),
  decide: (id: string, body: OAuthDecision) =>
    api.post<OAuthDecisionResult>(`/oauth/requests/${encodeURIComponent(id)}/decision`, body),
  listGrants: (linkId: string, includeRevoked = false) =>
    api.get<OAuthGrant[]>(`/oauth/links/${encodeURIComponent(linkId)}/grants`, {
      query: { include_revoked: includeRevoked || undefined },
    }),
  revokeGrant: (grantId: string) => api.del<OAuthGrant>(`/oauth/grants/${encodeURIComponent(grantId)}`),
};
