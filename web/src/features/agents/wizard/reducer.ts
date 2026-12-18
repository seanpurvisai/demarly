// State machine for the parked bridge path (Claude Code or Codex on this computer). The cloud and
// VPS tiles use connect-model.ts; this stays only because features/bridge/enroll-steps.tsx renders
// these steps when BRIDGE_CONNECT_ENABLED is on. Step 1 means "back on the tile grid".
import { BRIDGE_LABEL_MAX, enrollView } from "@/features/bridge/logic";
import type { BridgeLink } from "@/features/bridge/types";

import type { LinkKind } from "../types";

export type WizardStep = 1 | 2 | 3 | 4;

export const BRIDGE_STEP_TITLES: Record<Exclude<WizardStep, 1>, string> = {
  2: "Name",
  3: "Run the bridge",
  4: "Done",
};

/** The bridge enrollment in progress: the link, its one-time code and when the code runs out (local clock). */
export interface BridgeEnrollState {
  link: BridgeLink | null;
  code: string | null;
  deadline: number | null;
  /** False once the link vanished from the list (revoked from another window). */
  present: boolean;
}

export const initialBridgeState: BridgeEnrollState = { link: null, code: null, deadline: null, present: true };

export const BRIDGE_DEFAULT_LABEL = "My computer";

export interface WizardState {
  step: WizardStep;
  kind: Extract<LinkKind, "bridge">;
  label: string;
  bridge: BridgeEnrollState;
}

export const initialWizardState: WizardState = { step: 2, kind: "bridge", label: BRIDGE_DEFAULT_LABEL, bridge: initialBridgeState };

export type WizardAction =
  | { type: "patch"; patch: Partial<Pick<WizardState, "label">> }
  | { type: "back" }
  | { type: "bridge_code"; link: BridgeLink; code: string; deadline: number }
  | { type: "bridge_update"; link: BridgeLink | null }
  | { type: "bridge_restart" };

/** Can the current step move on? Step 3 waits for the bridge to connect with its harnesses. */
export function canContinue(s: WizardState): boolean {
  if (s.step === 2) return s.label.trim().length > 0 && s.label.trim().length <= BRIDGE_LABEL_MAX;
  if (s.step === 3) return enrollView(s.bridge.present ? s.bridge.link : null, null, 0) === "connected";
  return false;
}

export function wizardReducer(s: WizardState, a: WizardAction): WizardState {
  switch (a.type) {
    case "patch":
      return { ...s, ...a.patch };
    case "back":
      // Going back from a live code would orphan it: use bridge_restart instead.
      return s.step === 2 ? { ...s, step: 1 } : s;
    case "bridge_code":
      if (s.step !== 2 && s.step !== 3) return s;
      return { ...s, step: 3, bridge: { link: a.link, code: a.code, deadline: a.deadline, present: true } };
    case "bridge_update": {
      if (!s.bridge.link) return s;
      if (a.link && a.link.id !== s.bridge.link.id) return s;
      const bridge = a.link ? { ...s.bridge, link: a.link, present: true } : { ...s.bridge, present: false };
      const connected = enrollView(bridge.present ? bridge.link : null, null, 0) === "connected";
      // Arrive on "Done" the first time the bridge connects with harnesses; stay there after.
      return { ...s, bridge, step: s.step === 3 && connected ? 4 : s.step };
    }
    case "bridge_restart":
      return { ...s, step: 2, bridge: initialBridgeState };
  }
}
