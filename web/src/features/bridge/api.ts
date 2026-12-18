// Typed wrappers over the bridge enrollment REST routes (docs/build/BRIDGE.md).
import { api } from "@/lib/api";

import type { BridgeLink, BridgeLinkCreated } from "./types";

export const BRIDGE_LINKS_KEY = "/bridge/links";

export const bridgeApi = {
  listLinks: () => api.get<{ links: BridgeLink[] }>(BRIDGE_LINKS_KEY),
  createLink: (label: string) => api.post<BridgeLinkCreated>(BRIDGE_LINKS_KEY, { label }),
  /** Revokes the pending code and the enrolled credential. 404 when the link is unknown. */
  revokeLink: (id: string) => api.del<void>(`${BRIDGE_LINKS_KEY}/${id}`),
};
