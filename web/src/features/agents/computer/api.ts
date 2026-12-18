// Typed wrappers over the agent computer routes (api/demarly/features/agent_computer/router.py).
// Every route is scoped by the signed-in workspace; the live view path carries a short-lived,
// revocable screen capability and never a provider URL or credential.
import { api, apiUrl, ApiError, parseApiError, NETWORK_ERROR_MESSAGE } from "@/lib/api";

export type ComputerState = "unavailable" | "stopped" | "booting" | "running" | "error";
export type ScreenPolicy = "view" | "control";

export interface ControlInfo {
  holder: "none" | "you" | "someone_else";
  /** Only the holder gets the lease: the live view renews and hands back with it. */
  lease_id: string | null;
  expires_at: string | null;
}

export interface ComputerStatus {
  agent_id: string;
  provider: "fake" | "boat" | null;
  state: ComputerState;
  vm_state: string;
  screen_available: boolean;
  screen_width: number;
  screen_height: number;
  control: ControlInfo;
  agent_working: boolean;
  can_take_control: boolean;
  error_code: string | null;
  message: string;
  last_screenshot_at: string | null;
}

export interface LiveView {
  /** Relative to the API base, e.g. "/computer-screen/<capability>/". */
  path: string;
  policy: ScreenPolicy;
  expires_at: string;
}

const base = (agentId: string) => `/managed-agents/${encodeURIComponent(agentId)}/computer`;

export const computerKey = (agentId: string) => base(agentId);

export const computerApi = {
  status: (agentId: string) => api.get<ComputerStatus>(base(agentId)),
  start: (agentId: string, reconnect = false) => api.post<ComputerStatus>(`${base(agentId)}/start`, { reconnect }),
  live: (agentId: string, policy: ScreenPolicy) => api.post<LiveView>(`${base(agentId)}/live`, { policy }),
  takeControl: (agentId: string) => api.post<ComputerStatus>(`${base(agentId)}/control`),
  renewControl: (agentId: string, leaseId: string) => api.post<ComputerStatus>(`${base(agentId)}/control/renew`, { lease_id: leaseId }),
  handBack: (agentId: string) => api.del<ComputerStatus>(`${base(agentId)}/control`),
  /** The latest frame as a Blob (JPEG from a real screen, SVG from the demo one). */
  screenshot: async (agentId: string, signal?: AbortSignal): Promise<Blob> => {
    let res: Response;
    try {
      res = await fetch(apiUrl(`${base(agentId)}/screenshot`), { credentials: "include", cache: "no-store", signal });
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") throw new ApiError(0, "aborted", "The request was cancelled.");
      throw new ApiError(0, "network_error", NETWORK_ERROR_MESSAGE);
    }
    if (!res.ok) throw await parseApiError(res);
    return res.blob();
  },
};

/** The absolute URL of a live view for the iframe. Rejects anything that is not a screen path. */
export function liveViewUrl(view: Pick<LiveView, "path">): string {
  if (!/^\/computer-screen\/[A-Za-z0-9_\-]+=*\/$/.test(view.path)) throw new Error("Unexpected live view path.");
  return apiUrl(view.path);
}
