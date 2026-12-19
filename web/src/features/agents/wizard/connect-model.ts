// The connect screen's rules, kept pure so they are unit-tested: which tiles exist, which step a
// panel is on, which single primary action it offers, how failures map to a retry, the Grok deep
// link and the delivery words. Readiness only ever comes from the attempt's API phase.
import type { AgentProduct } from "../products";
import type { ConnectAttempt, ConnectPhase, DeliveryMode } from "../types";

// ---- tiles ------------------------------------------------------------------------------------

export type TileId = Extract<AgentProduct,
  | "openai_dot" | "claude_duet" | "grok_bot" | "muse"
  | "claude_code" | "codex" | "hermes_cli"
  | "hermes" | "openclaw" | "custom"
>;

export const DEFAULT_ACCESS_COPY =
  "By default, agents can read your workspace knowledge and look things up in your connected apps. Changes in your apps always wait for your approval.";

export interface Tile {
  product: TileId;
  name: string;
  /** Where the user does the vendor half: "ChatGPT", "your server". */
  where: string;
  line: string;
  family: "cloud" | "terminal" | "vps";
  experimental?: boolean;
}

export const TILES: Tile[] = [
  { product: "openai_dot", name: "OpenAI Dot", where: "ChatGPT", line: "Your Dot in ChatGPT", family: "cloud" },
  { product: "claude_duet", name: "Claude Duet", where: "Claude", line: "Duet on claude.ai", family: "cloud" },
  { product: "grok_bot", name: "Grok Bot", where: "Grok", line: "Your Bot in the Grok app", family: "cloud" },
  { product: "muse", name: "Muse", where: "Muse", line: "Your personal Muse", family: "cloud", experimental: true },
  { product: "claude_code", name: "Claude Code", where: "Claude Code", line: "Claude in a project", family: "terminal" },
  { product: "codex", name: "Codex", where: "Codex", line: "OpenAI’s CLI", family: "terminal" },
  { product: "hermes_cli", name: "Hermes CLI", where: "Hermes", line: "Interactive session", family: "terminal" },
  { product: "hermes", name: "Hermes", where: "your server", line: "Hermes on your VPS", family: "vps" },
  { product: "openclaw", name: "OpenClaw", where: "your server", line: "OpenClaw on your VPS", family: "vps" },
  { product: "custom", name: "Other VPS agent", where: "your server", line: "Any agent with a shell on a VPS", family: "vps" },
];

export function tileFor(product: string | null | undefined): Tile | null {
  return TILES.find((t) => t.product === product) ?? null;
}

// ---- steps and actions ------------------------------------------------------------------------

/** connector: add Demarly in the vendor app. message: send the setup message. finish: connected. */
export type Stage = "connector" | "message" | "finish";

export function stagesFor(tile: Tile): Stage[] {
  return tile.family === "vps" ? ["message", "finish"] : ["connector", "message", "finish"];
}

export type PrimaryAction =
  | "copy_url"
  | "copy_command"
  | "open_grok"
  | "copy_connector_message"
  | "copy_message"
  | "copy_vps_message"
  | "view_agent"
  | "start_again"
  | "new_code"
  | "reconnect"
  | "retry_consent";

export const PRIMARY_LABEL: Record<PrimaryAction, string> = {
  copy_url: "Copy connector URL",
  copy_command: "Copy command",
  open_grok: "Open Grok Bot",
  copy_connector_message: "Copy setup message",
  copy_message: "Copy setup message",
  copy_vps_message: "Copy setup message",
  view_agent: "View agent",
  start_again: "Start again",
  new_code: "Make a new code",
  reconnect: "Test again",
  retry_consent: "Try again",
};

/** Local, per-attempt record of what the user already did (survives reload through storage). */
export interface Acted {
  connector?: boolean;
  message?: boolean;
}

export type FailureKind = "expired" | "consent" | "check" | "closed";

export interface Failure {
  kind: FailureKind;
  stage: Stage;
  title: string;
  body: string;
  retry: PrimaryAction;
}

export interface PanelInput {
  tile: Tile;
  attempt: ConnectAttempt | null;
  acted: Acted;
  /** Server update timestamp of the consent rejection the owner dismissed. */
  consentDismissedAt?: string;
  /** Clock for the VPS pairing code; omit to ignore code expiry. */
  now?: number;
}

export interface PanelView {
  stage: Stage;
  primary: PrimaryAction | null;
  failure: Failure | null;
  registered: boolean;
  /** True once the user did this stage's action and the panel is waiting on the agent. */
  waiting: boolean;
}

export const REGISTRATION_PHASES: ConnectPhase[] = ["waiting", "authorized", "checking_tools"];
export const LIVE_PHASES: ConnectPhase[] = [...REGISTRATION_PHASES, "testing_wake"];

export function isLive(a: ConnectAttempt | null | undefined): boolean {
  return !!a && LIVE_PHASES.includes(a.phase);
}

export function isRegistered(a: ConnectAttempt | null | undefined): boolean {
  return !!a && a.registered_at !== null && a.agent_id !== null;
}

/** The primary action that moves the given stage forward for this tile. */
export function stageAction(tile: Tile, stage: Stage, attempt: ConnectAttempt | null): PrimaryAction | null {
  if (stage === "finish") {
    return "view_agent";
  }
  if (tile.family === "vps") return "copy_vps_message";
  if (stage === "connector") {
    if (tile.family === "terminal" && attempt?.terminal_commands?.add) return "copy_command";
    if (tile.product === "grok_bot") return "open_grok";
    if (tile.product === "muse") return "copy_connector_message";
    return "copy_url";
  }
  if (tile.product === "grok_bot" && attempt && grokPromptLink(attempt.setup_message) !== null) return "open_grok";
  return "copy_message";
}

export function panelView({ tile, attempt, acted, consentDismissedAt, now }: PanelInput): PanelView {
  const stages = stagesFor(tile);
  const first = stages[0];
  if (!attempt) return { stage: first, primary: null, failure: null, registered: false, waiting: false };
  const registered = isRegistered(attempt);
  const failure = failureFor(tile, attempt, consentDismissedAt, now);
  if (failure) return { stage: failure.stage, primary: failure.retry, failure, registered, waiting: false };

  let stage: Stage;
  if (attempt.phase === "connected" || attempt.phase === "testing_wake" || registered) stage = "finish";
  else if (tile.family === "vps" || attempt.phase !== "waiting") stage = "message";
  else stage = "connector";

  const waiting = stage === "connector" ? !!acted.connector : stage === "message" ? !!acted.message : attempt.phase === "testing_wake";
  return { stage, primary: stageAction(tile, stage, attempt), failure: null, registered, waiting };
}

const CHECK_ERRORS: Record<string, string> = {
  delivery_check_expired: "The test ran out of time before the agent answered.",
  link_inactive: "The connection was turned off during the test.",
  cancelled: "The test was cancelled.",
};

function failureFor(tile: Tile, a: ConnectAttempt, consentDismissedAt?: string, now?: number): Failure | null {
  const first = stagesFor(tile)[0];
  if (a.phase === "expired" || a.error_code === "attempt_expired") {
    return {
      kind: "expired",
      stage: first,
      title: "This setup link expired",
      body: `Setup links last 30 minutes and this one ran out before ${tile.name} registered. Start again for a fresh link; the old one no longer works.`,
      retry: "start_again",
    };
  }
  if (a.phase === "failed") {
    if (isRegistered(a)) {
      return {
        kind: "check",
        stage: "finish",
        title: "The wake test did not pass",
        body: `${CHECK_ERRORS[a.error_code ?? ""] ?? "The agent did not confirm the test."} ${tile.name} is still on your map and picks up work when you ask it to check Demarly.`,
        retry: "reconnect",
      };
    }
    const why =
      a.error_code === "cancelled"
        ? "Setup was cancelled, so this link no longer works."
        : a.error_code === "agent_changed"
          ? "The agent card changed while this setup was open."
          : a.error_code === "link_inactive"
            ? "The setup link was turned off before the agent registered."
            : "Setup stopped before the agent registered.";
    return { kind: "closed", stage: first, title: "This setup closed", body: `${why} Start again for a fresh link.`, retry: "start_again" };
  }
  if (tile.family === "terminal" && a.auth_mode !== "oauth" && !isRegistered(a)) {
    return {
      kind: "closed",
      stage: first,
      title: "Start again to sign in",
      body: "This earlier setup uses a token. Start a new connection to sign in through your browser.",
      retry: "start_again",
    };
  }
  if (tile.family === "vps" && pairingExpired(a, now)) {
    return {
      kind: "expired",
      stage: "message",
      title: "The one-time code expired",
      body: "Codes in the setup message last 10 minutes. Make a new code, then send the new message. The old one no longer works.",
      retry: "new_code",
    };
  }
  if (
    a.error_code === "consent_rejected" && a.phase === "waiting" && tile.family !== "vps"
    && a.updated_at !== consentDismissedAt
  ) {
    return {
      kind: "consent",
      stage: "connector",
      title: "Access was declined",
      body: tile.family === "terminal"
        ? `Sign in again from ${tile.where} and choose Allow in Demarly. You can use the same link.`
        : `To connect ${tile.name}, go back to ${tile.where}, choose Connect again, then Allow. You can use the same link.`,
      retry: "retry_consent",
    };
  }
  return null;
}

/** A VPS attempt's pairing code ran out before the agent registered. */
export function pairingExpired(a: ConnectAttempt, now?: number): boolean {
  if (now === undefined || !a.pairing_expires_at || isRegistered(a) || !REGISTRATION_PHASES.includes(a.phase)) return false;
  return Date.parse(a.pairing_expires_at) <= now;
}

// ---- progress ---------------------------------------------------------------------------------

export type ProgressState = "done" | "current" | "todo";
export interface ProgressItem {
  phase: ConnectPhase;
  label: string;
  state: ProgressState;
}

const PROGRESS_LABEL: Partial<Record<ConnectPhase, string>> = {
  waiting: "Waiting for your agent…",
  authorized: "Authorized",
  checking_tools: "Checking tools",
  testing_wake: "Testing wake",
  connected: "Connected",
};

/** Phase rows exactly as the API reports them. Testing wake only appears once the API reached it. */
export function progressItems(a: ConnectAttempt | null): ProgressItem[] {
  const reached = new Set<ConnectPhase>(a ? (Object.keys(a.phase_timestamps) as ConnectPhase[]) : []);
  if (a) reached.add(a.phase);
  const order: ConnectPhase[] = ["waiting", "authorized", "checking_tools", ...(reached.has("testing_wake") ? (["testing_wake"] as ConnectPhase[]) : []), "connected"];
  const current = a?.phase ?? null;
  const at = current ? order.indexOf(current) : -1;
  return order.map((phase, i) => {
    let state: ProgressState = "todo";
    if (current === "connected" && phase === "connected") state = "done";
    else if (phase === current) state = "current";
    else if (at >= 0 ? i < at : false) state = "done";
    else if ((current === "failed" || current === "expired") && reached.has(phase)) state = "done";
    if (phase === "waiting" && state === "current" && a?.terminal_commands) return { phase, label: "Waiting for sign-in…", state };
    if (phase === "waiting" && state === "done") return { phase, label: "Link opened", state };
    return { phase, label: PROGRESS_LABEL[phase] ?? phase, state };
  });
}

// ---- delivery ---------------------------------------------------------------------------------

export const DELIVERY_LABEL: Record<DeliveryMode, string> = {
  wakes_on_handoff: "Wakes on handoff",
  checks_on_schedule: "Checks on a schedule",
  checks_when_asked: "Checks when asked",
  wakes_via_browser: "Wakes through Demarly's browser",
  unverified: "Delivery not tested yet",
};

/** Plain words for the API's delivery mode. Unknown modes use the server's own label, unverified. */
export function deliveryLabel(mode: DeliveryMode, serverLabel?: string): { label: string; verified: boolean } {
  if (Object.hasOwn(DELIVERY_LABEL, mode)) return { label: DELIVERY_LABEL[mode], verified: mode !== "unverified" };
  return { label: serverLabel || DELIVERY_LABEL.unverified, verified: false };
}

// ---- messages ---------------------------------------------------------------------------------

/** Grok Bot's documented prompt deep link carries at most this many characters of text. */
export const GROK_PROMPT_MAX = 1000;

/** `grokbot://app/v1/prompt?text=…`, or null when the text is empty or over the cap. No id targets the primary Bot. */
export function grokPromptLink(text: string, botId?: string): string | null {
  if (!text.trim() || Array.from(text).length > GROK_PROMPT_MAX) return null;
  const id = botId?.trim() ? `id=${encodeURIComponent(botId.trim())}&` : "";
  return `grokbot://app/v1/prompt?${id}text=${encodeURIComponent(text)}`;
}

export function grokConnectorPrompt(mcpUrl: string): string {
  return `Add Demarly as a remote MCP connector at ${mcpUrl} using OAuth.`;
}

export function museConnectorMessage(a: Pick<ConnectAttempt, "mcp_url" | "setup_message">): string {
  return (
    `Create a custom connector named Demarly for this MCP server: ${a.mcp_url}. Use Streamable HTTP and OAuth, ` +
    `then open the approval screen for me. Once it is connected, do this:\n\n${a.setup_message}`
  );
}

/** The VPS message: the API's setup message plus the bearer its MCP client needs. Paste only in a private chat. */
export function vpsMessage(setupMessage: string, secret: string): string {
  return (
    `${setupMessage}\n\nDemarly credential for the private MCP configuration (Authorization: Bearer): ${secret}\n` +
    "Store it only in that private configuration. Keep it out of replies, logs and shared chats."
  );
}

// ---- time -------------------------------------------------------------------------------------

/** Whole minutes left before the registration deadline (or a VPS code's, if sooner), or null. */
export function minutesLeft(a: ConnectAttempt | null, now: number): number | null {
  if (!a || !REGISTRATION_PHASES.includes(a.phase)) return null;
  const deadline = Math.min(Date.parse(a.expires_at), a.pairing_expires_at ? Date.parse(a.pairing_expires_at) : Infinity);
  const ms = deadline - now;
  return ms > 0 ? Math.max(1, Math.floor(ms / 60_000)) : null;
}

/**
 * Keep whichever copy of an attempt the API wrote last (SSE and fetches can arrive out of order).
 * Events carry the non-owner view, which withholds a VPS pairing message: keep the owner's copy.
 */
export function newerAttempt(current: ConnectAttempt | undefined, next: ConnectAttempt, fromEvent = false): ConnectAttempt {
  if (!current || current.id !== next.id) return next;
  if (Date.parse(next.updated_at) < Date.parse(current.updated_at)) return current;
  return fromEvent ? { ...next, setup_message: current.setup_message } : next;
}

// ---- saved progress (reload and second tab) ---------------------------------------------------

export const STORE_KEY = "demarly-connect-v1";

export interface SavedProgress {
  /** Attempt per tile, so reopening a tile in any tab resumes it. */
  attempts: Partial<Record<TileId, string>>;
  acted: Record<string, Acted>;
  /** Consent denials the user dismissed with Try again, per attempt. */
  consentDismissed: Record<string, string>;
}

export const EMPTY_PROGRESS: SavedProgress = { attempts: {}, acted: {}, consentDismissed: {} };

export function parseProgress(raw: string | null): SavedProgress {
  if (!raw) return EMPTY_PROGRESS;
  try {
    const v = JSON.parse(raw) as Partial<SavedProgress>;
    return {
      attempts: v.attempts && typeof v.attempts === "object" ? v.attempts : {},
      acted: v.acted && typeof v.acted === "object" ? v.acted : {},
      consentDismissed: v.consentDismissed && typeof v.consentDismissed === "object" ? v.consentDismissed : {},
    };
  } catch {
    return EMPTY_PROGRESS;
  }
}

export function forgetAttempt(p: SavedProgress, id: string): SavedProgress {
  const attempts = Object.fromEntries(Object.entries(p.attempts).filter(([, v]) => v !== id)) as SavedProgress["attempts"];
  const acted = { ...p.acted };
  delete acted[id];
  const consentDismissed = { ...p.consentDismissed };
  delete consentDismissed[id];
  return { attempts, acted, consentDismissed };
}
