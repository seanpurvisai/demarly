// Pure helpers for managed (Boat) agents: setup states in words, which runtime actions apply,
// error wording, and the create retry key. No React here, so all of it is unit-testable.
import { ApiError } from "@/lib/api";

import type { Agent, ManagedAction, ManagedChoice, ManagedCreate, ManagedInfo, ManagedState } from "./types";

/** The colours the mark can take. Display names and availability come from the server's options. */
export const MANAGED_COLOR_IDS = [
  "lime", "gold", "amber", "ochre", "sand", "copper", "rust", "terracotta",
  "coral", "brick", "crimson", "raspberry", "rose", "orchid", "plum", "lilac",
  "iris", "indigo", "cobalt", "azure", "sky", "cyan", "lagoon", "teal",
  "jade", "mint", "fern", "moss", "olive", "taupe", "slate", "graphite"
] as const;
/** What the mark shows when a colour id is missing or unknown. */
export const MANAGED_FALLBACK_COLOR = "slate";

export function isManaged(agent: Pick<Agent, "adapter_type" | "is_orchestrator">): boolean {
  return agent.adapter_type === "boat_managed" && !agent.is_orchestrator;
}

export function managedColor(managed: Pick<ManagedInfo, "color"> | null | undefined): string {
  const color = managed?.color;
  return color && (MANAGED_COLOR_IDS as readonly string[]).includes(color) ? color : MANAGED_FALLBACK_COLOR;
}

/** Display name for an option id, falling back to the id so an unlisted choice still reads. */
export function choiceLabel(choices: ManagedChoice[] | undefined, id: string): string {
  return choices?.find((c) => c.id === id)?.label ?? id;
}

// ---- state -----------------------------------------------------------------------------------

const TRANSIENT: ReadonlySet<ManagedState> = new Set(["provisioning", "starting", "stopping", "deleting"]);

/** The server is still moving this agent between states, so the UI keeps asking. */
export function isTransient(managed: Pick<ManagedInfo, "state"> | null | undefined): boolean {
  return !!managed && TRANSIENT.has(managed.state);
}

export const MANAGED_REFRESH_MS = 4000;

/** SWR `refreshInterval` for a list or a single agent: poll only while something is in motion. */
export function refreshWhileSettingUp(latest: Agent | Agent[] | undefined): number {
  const list = Array.isArray(latest) ? latest : latest ? [latest] : [];
  return list.some((a) => isManaged(a) && isTransient(a.managed)) ? MANAGED_REFRESH_MS : 0;
}

/**
 * The status word for a managed agent that is not simply ready. `status` is a StatusPill vocabulary
 * value (word + glyph + tone) and `label` overrides the word where setup needs more precise wording.
 * Returns null when the ordinary agent status should show (ready, or no managed info).
 */
export function managedPill(managed: Pick<ManagedInfo, "state"> | null | undefined): { status: string; label: string } | null {
  switch (managed?.state) {
    case "provisioning":
      return { status: "processing", label: "Setting up" };
    case "starting":
      return { status: "processing", label: "Starting" };
    case "stopping":
      return { status: "stop_requested", label: "Stopping" };
    case "stopped":
      return { status: "paused", label: "Stopped" };
    case "deleting":
      return { status: "processing", label: "Deleting" };
    case "failed":
      return { status: "failed", label: "Setup failed" };
    case "deleted":
      return { status: "cancelled", label: "Deleted" };
    default:
      return null;
  }
}

/** One plain sentence about what is happening, for the detail view. */
export function managedStateLine(managed: Pick<ManagedInfo, "state">): string {
  switch (managed.state) {
    case "provisioning":
      return "Setting up its dedicated computer. This can take a few minutes, and you can close this panel.";
    case "ready":
      return "Its computer is running and it can take work.";
    case "starting":
      return "Starting its computer. It takes work again once it is ready.";
    case "stopping":
      return "Stopping its computer. Work it already accepted is finished or handed back first.";
    case "stopped":
      return "Its computer is stopped. Its files are kept, and nothing is sent to it until you start it.";
    case "deleting":
      return "Deleting its computer and the files on it. This stays here until the provider confirms.";
    case "failed":
      return "Setup did not finish. Nothing is lost: try again, or delete the agent.";
    case "deleted":
      return "Its computer has been deleted.";
  }
}

/** Runtime actions that make sense for a state, in the order they are shown. */
export function managedActions(state: ManagedState): ManagedAction[] {
  switch (state) {
    case "ready":
      return ["stop", "restart"];
    case "stopped":
      return ["start"];
    case "failed":
      return ["retry"];
    default:
      return [];
  }
}

export const ACTION_LABEL: Record<ManagedAction, string> = {
  start: "Start",
  stop: "Stop",
  restart: "Restart",
  retry: "Retry setup",
};

export const ACTION_NOTE: Record<ManagedAction, string> = {
  start: "Starts its computer again. Its files and settings are kept.",
  stop: "Stops its computer, which also stops the compute charge. This is not the same as cancelling a handoff.",
  restart: "Restarts its computer. Finish or cancel any handoff first.",
  retry: "Tries the setup again on the same agent.",
};

export const ACTION_DONE: Record<ManagedAction, string> = {
  start: "Starting",
  stop: "Stopping",
  restart: "Restarting",
  retry: "Retrying setup for",
};

/** Whether a deletion can still be asked for. Once it is under way or done there is nothing to confirm. */
export function canDelete(state: ManagedState): boolean {
  return state === "ready" || state === "failed" || state === "stopped";
}

/** Whether a name, model or colour edit is accepted in this state. */
export function canEditManaged(state: ManagedState): boolean {
  return state !== "deleting" && state !== "deleted";
}

/** A support code is shown beside the plain sentence, never instead of it. */
export function managedErrorLine(managed: Pick<ManagedInfo, "state" | "error_code">): { text: string; code: string | null } | null {
  if (managed.state !== "failed" && !managed.error_code) return null;
  if (managed.error_code === "billing_required") {
    return { text: "Boat requires billing on this workspace before it can create the computer.", code: managed.error_code };
  }
  return {
    text: managed.state === "failed" ? "Setup stopped with an error." : "The last change did not go through.",
    code: managed.error_code,
  };
}

// ---- create: input and retry key --------------------------------------------------------------

export function normaliseCreate(input: ManagedCreate): ManagedCreate {
  return { name: input.name.trim(), model_id: input.model_id, color: input.color };
}

/** Two attempts with the same signature are the same request, so they may share one key. */
export function createSignature(input: ManagedCreate): string {
  const n = normaliseCreate(input);
  return JSON.stringify([n.name, n.model_id, n.color]);
}

/**
 * True when the request may have been applied although no answer arrived: the connection dropped or
 * the server answered with a failure that does not say whether the work started. Retrying such a
 * create with a new key could make a second agent and a second computer.
 */
export function isAmbiguousFailure(err: unknown): boolean {
  if (!(err instanceof ApiError)) return true;
  if (err.code === "aborted") return true;
  return err.status === 0 || err.status === 408 || err.status >= 500;
}

export type KeyMemory = { signature: string; key: string } | null;

export function mintKey(): string {
  const c = globalThis.crypto;
  if (c && typeof c.randomUUID === "function") return c.randomUUID();
  const bytes = new Uint8Array(16);
  if (c && typeof c.getRandomValues === "function") c.getRandomValues(bytes);
  else for (let i = 0; i < bytes.length; i++) bytes[i] = Math.floor(Math.random() * 256);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

/** The key for this attempt: the remembered one for an identical retry, otherwise a fresh one. */
export function attemptKey(memory: KeyMemory, signature: string, mint: () => string = mintKey): string {
  return memory && memory.signature === signature ? memory.key : mint();
}

/**
 * What to remember after an attempt. Accepted: nothing. A refusal that says nothing was created: nothing
 * (a corrected retry is a new request). An ambiguous failure: the key, so the same input replays safely.
 */
export function memoryAfter(signature: string, key: string, outcome: "accepted" | unknown): KeyMemory {
  if (outcome === "accepted") return null;
  return isAmbiguousFailure(outcome) ? { signature, key } : null;
}

/** Plain words for the create failures the API names; anything else shows the server's own message. */
export function createFailureMessage(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.status === 0) return "Cannot reach the Demarly API. Your entries are kept. Try again and it will not create a second agent.";
    if (err.status >= 500) return "The API did not confirm the request. Your entries are kept. Trying again will not create a second agent.";
    if (err.status === 403) return "Only the workspace owner can create agents.";
    return err.message;
  }
  return err instanceof Error && err.message ? err.message : "That did not work. Try again.";
}

/** Fields that differ between what the agent has and what the form holds, for a partial PATCH. */
export function managedPatch(
  current: { name: string; managed: Pick<ManagedInfo, "model_id" | "color"> },
  next: { name: string; model_id: string; color: string },
): Partial<ManagedCreate> {
  const patch: Partial<ManagedCreate> = {};
  const name = next.name.trim();
  if (name !== current.name) patch.name = name;
  if (next.model_id !== current.managed.model_id) patch.model_id = next.model_id;
  if (next.color !== current.managed.color) patch.color = next.color;
  return patch;
}

/** "$13" for whole amounts, "$13.14" otherwise. */
export function formatMonthly(usd: number): string {
  return Number.isInteger(usd) ? `$${usd}` : `$${usd.toFixed(2)}`;
}
