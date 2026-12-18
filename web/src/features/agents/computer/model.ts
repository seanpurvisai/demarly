// Pure rules for the computer panel: what to call a state, how often to ask again, and what the
// live frame's reports mean. Kept free of React so they are tested directly.
import type { ComputerState, ComputerStatus } from "./api";

/** Status as word + glyph: a StatusPill status from src/lib/status.ts and the word to show. */
export function computerPill(status: Pick<ComputerStatus, "state" | "control" | "agent_working">): { status: string; label: string } {
  switch (status.state) {
    case "running":
      if (status.control.holder === "you") return { status: "needs_you", label: "You are in control" };
      if (status.control.holder === "someone_else") return { status: "needs_you", label: "Someone else is in control" };
      return status.agent_working ? { status: "working", label: "Live, agent working" } : { status: "ready", label: "Live" };
    case "booting":
      return { status: "processing", label: "Starting" };
    case "stopped":
      return { status: "offline", label: "Stopped" };
    case "error":
      return { status: "error", label: "Not responding" };
    default:
      return { status: "offline", label: "Not available" };
  }
}

/** SWR refresh interval for the status: quick while starting, slower while live, idle otherwise. */
export function statusRefresh(status: Pick<ComputerStatus, "state"> | undefined): number {
  if (!status) return 0;
  if (status.state === "booting") return 2000;
  if (status.state === "running") return 10_000;
  return 30_000;
}

/** Seconds between thumbnail frames while the panel is on screen. */
export const THUMBNAIL_SECONDS = 5;
/** Renew the control lease (5 minutes on the API) well before it ends. */
export const RENEW_SECONDS = 60;
/** A frame that has not connected by then shows Retry instead of a blank screen. */
export const CONNECT_TIMEOUT_MS = 15_000;

export function canShowScreen(state: ComputerState): boolean {
  return state === "running";
}

/** What the live frame posts to the app: `{ demarlyScreen: state }`. */
export type FrameReport = "loading" | "connecting" | "connected" | "failed" | "disconnected";
const REPORTS: readonly FrameReport[] = ["loading", "connecting", "connected", "failed", "disconnected"];

export function readFrameReport(data: unknown): FrameReport | null {
  if (!data || typeof data !== "object") return null;
  const value = (data as { demarlyScreen?: unknown }).demarlyScreen;
  return typeof value === "string" && (REPORTS as readonly string[]).includes(value) ? (value as FrameReport) : null;
}

const TOOLS_UNFINISHED = "Installing the screen tools on this computer did not finish. Reconnect to try again.";

/** Why a screen is in the error state, from its stored error code. Falls back to the API's words. */
export function computerStateMessage(status: Pick<ComputerStatus, "state" | "error_code" | "message">): string {
  if (status.state !== "error") return status.message;
  switch (status.error_code) {
    case "desktop_tools_missing":
      return "This computer lacks the screen tools (x11vnc, websockify, noVNC) and Demarly could not install them.";
    case "desktop_tools_install_failed":
    case "screen_tools_upload_failed":
    case "screen_tools_digest_mismatch":
      return TOOLS_UNFINISHED;
    default:
      return status.message;
  }
}

/** Plain-language reasons for API refusals the panel can hit. */
export function computerError(code: string | undefined, fallback: string): string {
  switch (code) {
    case "computer_agent_working":
      return "The agent is working. Let its handoff finish or cancel it, then take control.";
    case "computer_controlled_by_other":
      return "Someone else is controlling this screen.";
    case "computer_control_ended":
      return "Your control of this screen ended. Take control again.";
    case "computer_not_running":
      return "The screen is not running. Start it first.";
    case "computer_unavailable":
      return "The screen is not available with the current compute provider.";
    case "computer_provider_error":
      return "The screen did not respond.";
    default:
      return fallback;
  }
}
