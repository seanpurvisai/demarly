// REST contract for bridge links: docs/build/BRIDGE.md "Enrollment REST". Keep in step with it.

export type BridgeHarnessKind = "claude" | "codex";
export type BridgeLinkStatus = "pending" | "active" | "disabled" | "revoked";

export interface BridgeHarness {
  kind: BridgeHarnessKind;
  version: string;
  agent_id: string;
}

export interface BridgeLink {
  id: string;
  public_id: string;
  label: string;
  status: BridgeLinkStatus;
  enrolled_at: string | null;
  last_seen_at: string | null;
  /** A recent authenticated hello or heartbeat (45-second window). */
  online: boolean;
  harnesses: BridgeHarness[];
}

export interface BridgeLinkCreated {
  link: BridgeLink;
  /** One-time enrollment code. Shown once; the API keeps only a hash. */
  code: string;
  code_expires_at: string;
}
