import { describe, expect, it } from "vitest";

import type { BridgeLink } from "@/features/bridge/types";

import { canContinue, initialWizardState, wizardReducer, type WizardAction, type WizardState } from "./reducer";

const run = (actions: WizardAction[], from: WizardState = initialWizardState) => actions.reduce(wizardReducer, from);

describe("parked bridge path", () => {
  const pending: BridgeLink = { id: "b1", public_id: "lnk_b1", label: "My computer", status: "pending", enrolled_at: null, last_seen_at: null, online: false, harnesses: [] };
  const enrolled: BridgeLink = { ...pending, status: "active", enrolled_at: "2026-12-02T10:01:00Z" };
  const online: BridgeLink = { ...enrolled, online: true, last_seen_at: "2026-12-02T10:01:05Z" };
  const found: BridgeLink = { ...online, harnesses: [{ kind: "claude", version: "2.1.0", agent_id: "a1" }, { kind: "codex", version: "0.50.0", agent_id: "a2" }] };
  const atRun = run([{ type: "bridge_code", link: pending, code: "dbe_x", deadline: 123 }]);

  it("starts on the name step with My computer", () => {
    expect(initialWizardState.step).toBe(2);
    expect(initialWizardState.label).toBe("My computer");
  });

  it("needs a label of at most 200 characters, and moves on only through bridge_code", () => {
    expect(canContinue(initialWizardState)).toBe(true);
    expect(canContinue(wizardReducer(initialWizardState, { type: "patch", patch: { label: "  " } }))).toBe(false);
    expect(canContinue(wizardReducer(initialWizardState, { type: "patch", patch: { label: "x".repeat(201) } }))).toBe(false);
    expect(atRun.step).toBe(3);
    expect(atRun.bridge).toEqual({ link: pending, code: "dbe_x", deadline: 123, present: true });
  });

  it("waits on step 3 through enroll and a connection with no harness, then lands on Done", () => {
    let s = wizardReducer(atRun, { type: "bridge_update", link: enrolled });
    expect(s.step).toBe(3);
    expect(canContinue(s)).toBe(false);
    s = wizardReducer(s, { type: "bridge_update", link: online });
    expect(s.step).toBe(3);
    s = wizardReducer(s, { type: "bridge_update", link: found });
    expect(s.step).toBe(4);
    expect(wizardReducer(s, { type: "bridge_update", link: enrolled }).step).toBe(4);
  });

  it("ignores updates for another link and marks a vanished link", () => {
    expect(wizardReducer(atRun, { type: "bridge_update", link: { ...found, id: "other" } })).toBe(atRun);
    const gone = wizardReducer(atRun, { type: "bridge_update", link: null });
    expect(gone.bridge.present).toBe(false);
    expect(wizardReducer(gone, { type: "bridge_update", link: pending }).bridge.present).toBe(true);
  });

  it("blocks back from a live code, restarts from the name step, and back from there leaves the path", () => {
    expect(wizardReducer(atRun, { type: "back" }).step).toBe(3);
    const s = wizardReducer(wizardReducer(atRun, { type: "bridge_update", link: null }), { type: "bridge_restart" });
    expect(s.step).toBe(2);
    expect(s.bridge.link).toBeNull();
    expect(wizardReducer(s, { type: "back" }).step).toBe(1);
  });
});
