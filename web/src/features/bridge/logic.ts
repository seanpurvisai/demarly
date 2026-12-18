// Pure helpers for the bridge flow: API origin, commands, code expiry and connection state.
import type { AgentProduct } from "@/features/agents/products";

import type { BridgeHarnessKind, BridgeLink } from "./types";

/** The API says codes last 10 minutes (BRIDGE.md). */
export const CODE_LIFETIME_MS = 10 * 60_000;
export const DEFAULT_BRIDGE_LABEL = "My computer";
export const BRIDGE_LABEL_MAX = 200;

export const HARNESS_PRODUCT: Record<BridgeHarnessKind, AgentProduct> = { claude: "claude_code", codex: "codex" };
export const HARNESS_NAME: Record<BridgeHarnessKind, string> = { claude: "Claude Code", codex: "Codex" };

/**
 * The origin the bridge CLI wants for `--api`: the configured API base without its `/api` suffix.
 * A relative base resolves against `fallbackOrigin` (the page's own origin).
 */
export function apiOrigin(apiBase: string, fallbackOrigin = ""): string {
  let base = apiBase.trim().replace(/\/+$/, "");
  if (!/^https?:\/\//i.test(base)) base = `${fallbackOrigin.replace(/\/+$/, "")}${base.startsWith("/") || !base ? "" : "/"}${base}`;
  return base.replace(/\/api$/i, "");
}

export interface BridgeCommand {
  label: string;
  command: string;
}

/** The commands from bridge/README.md, in order, for PowerShell or Git Bash at the repo root. */
export function enrollCommands(origin: string, code: string): BridgeCommand[] {
  return [
    { label: "Go to the bridge folder", command: "cd bridge" },
    { label: "Install it (once)", command: "npm.cmd install" },
    { label: "Enroll with your code", command: `npm.cmd start -- enroll --api ${origin} --code ${code}` },
    { label: "Start the bridge", command: "npm.cmd start -- start" },
  ];
}

/**
 * When the code runs out, on this browser's clock. The API's timestamp is on its clock, so the
 * deadline is never later than the code's full lifetime counted from when we received it: the
 * countdown may run slightly short, never long.
 */
export function codeDeadline(expiresAt: string, receivedAt: number): number {
  const server = Date.parse(expiresAt);
  const local = receivedAt + CODE_LIFETIME_MS;
  return Number.isFinite(server) ? Math.min(server, local) : local;
}

/** Whole seconds left, never negative. */
export function secondsLeft(deadline: number, now: number): number {
  return Math.max(0, Math.ceil((deadline - now) / 1000));
}

/** 597 -> "9:57". */
export function formatCountdown(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

export type BridgeState = "revoked" | "disabled" | "not_enrolled" | "connected" | "offline";

/** Connection state as a StatusPill status and a word. Never colour alone: the pill adds the glyph. */
export const BRIDGE_STATE_PILL: Record<BridgeState, { status: string; label: string }> = {
  connected: { status: "connected", label: "Connected" },
  offline: { status: "offline", label: "Offline" },
  not_enrolled: { status: "pending", label: "Not enrolled yet" },
  disabled: { status: "paused", label: "Disabled" },
  revoked: { status: "cancelled", label: "Revoked" },
};

export function bridgeState(link: Pick<BridgeLink, "status" | "enrolled_at" | "online">): BridgeState {
  if (link.status === "revoked") return "revoked";
  if (link.status === "disabled") return "disabled";
  if (!link.enrolled_at) return "not_enrolled";
  return link.online ? "connected" : "offline";
}

/**
 * Where the enrollment flow stands, from the latest link view and the code deadline.
 * `link` is null when the link is gone from the list (revoked elsewhere).
 */
export type EnrollView = "waiting_code" | "expired" | "waiting_start" | "no_harness" | "connected" | "revoked";

export function enrollView(link: BridgeLink | null, deadline: number | null, now: number): EnrollView {
  if (!link || link.status === "revoked" || link.status === "disabled") return "revoked";
  if (!link.enrolled_at) return deadline !== null && now >= deadline ? "expired" : "waiting_code";
  if (!link.online) return "waiting_start";
  return link.harnesses.length ? "connected" : "no_harness";
}

/** "Last seen 3 min ago" style line for an enrolled link, or the honest reason there is none. */
export function lastSeenWords(link: Pick<BridgeLink, "enrolled_at" | "last_seen_at" | "online">, relative: (iso: string) => string): string {
  if (!link.enrolled_at) return "Waiting for the bridge to enroll";
  if (link.online) return link.last_seen_at ? `Heard from ${relative(link.last_seen_at)}` : "Connected";
  return link.last_seen_at ? `Last seen ${relative(link.last_seen_at)}` : "Enrolled, never connected";
}
