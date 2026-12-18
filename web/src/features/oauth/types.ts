// Shapes of the consent API (docs/build/OAUTH.md §4).

export type OAuthClient = {
  client_id: string;
  name: string;
  uri: string | null;
  host: string | null;
  /** True when the client id is the URL of its own metadata document (the host vouches for the name). */
  verified_by_url: boolean;
};

export type OAuthAgent = { public_id: string | null; name: string | null; title: string | null };

export type OAuthRequestView = {
  id: string;
  client: OAuthClient;
  redirect_host: string;
  redirect_uri: string;
  link: {
    id: string;
    label: string;
    kind: string;
    status: string;
    mcp_url: string;
    agents: OAuthAgent[];
  };
  scopes: string[];
  requested_scopes?: string[];
  expires_at: string;
};

export type OAuthDecision = { approve: boolean; scopes?: string[] };
export type OAuthDecisionResult = { approved: boolean; redirect_url: string };

export type OAuthGrant = {
  id: string;
  link_id: string;
  client: OAuthClient;
  scopes: string[];
  status: "active" | "revoked" | "pending";
  created_at: string;
  last_used_at: string | null;
  revoked_at: string | null;
  revoked_reason: string | null;
};
