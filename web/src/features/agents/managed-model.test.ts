import { describe, expect, it } from "vitest";

import { ApiError } from "@/lib/api";

import {
  attemptKey,
  canDelete,
  createFailureMessage,
  createSignature,
  formatMonthly,
  isAmbiguousFailure,
  isManaged,
  isTransient,
  managedActions,
  managedColor,
  managedErrorLine,
  managedPatch,
  managedPill,
  memoryAfter,
  refreshWhileSettingUp,
} from "./managed-model";
import { products, resolveProduct, selectableProducts } from "./products";
import type { Agent, ManagedInfo, ManagedState } from "./types";

const info = (state: ManagedState, extra: Partial<ManagedInfo> = {}): ManagedInfo => ({
  state, model_id: "demo-grok", color: "lime", operation_id: null, error_code: null, ...extra,
});
const agent = (state: ManagedState): Agent => ({
  id: "a", adapter_type: "boat_managed", is_orchestrator: false, managed: info(state),
} as unknown as Agent);

describe("create retry key", () => {
  const input = { name: "  Scout ", model_id: "demo-grok", color: "lime" };
  const sig = createSignature(input);

  it("treats the same input as the same request, ignoring stray spaces around the name", () => {
    expect(createSignature({ ...input, name: "Scout" })).toBe(sig);
    expect(createSignature({ ...input, color: "cyan" })).not.toBe(sig);
    expect(createSignature({ ...input, model_id: "demo-claude" })).not.toBe(sig);
  });

  it("keeps the key after an unanswered request and reuses it for the same input", () => {
    for (const lost of [new ApiError(0, "network_error", "x"), new ApiError(504, "http_504", "x"), new ApiError(408, "http_408", "x"), new ApiError(0, "aborted", "x"), new Error("boom")]) {
      expect(isAmbiguousFailure(lost)).toBe(true);
      const memory = memoryAfter(sig, "key-1", lost);
      expect(attemptKey(memory, sig, () => "fresh")).toBe("key-1");
    }
  });

  it("mints a new key when the input changed after an ambiguous failure", () => {
    const memory = memoryAfter(sig, "key-1", new ApiError(0, "network_error", "x"));
    expect(attemptKey(memory, createSignature({ ...input, color: "coral" }), () => "fresh")).toBe("fresh");
  });

  it("forgets the key once the server refused or accepted the request", () => {
    expect(memoryAfter(sig, "key-1", "accepted")).toBeNull();
    for (const refused of [new ApiError(422, "validation_error", "x"), new ApiError(403, "http_403", "x"), new ApiError(409, "name_taken", "x"), new ApiError(429, "http_429", "x")]) {
      expect(isAmbiguousFailure(refused)).toBe(false);
      expect(memoryAfter(sig, "key-1", refused)).toBeNull();
    }
    expect(attemptKey(null, sig, () => "fresh")).toBe("fresh");
  });

  it("explains a lost answer without promising a second agent", () => {
    expect(createFailureMessage(new ApiError(0, "network_error", "x"))).toMatch(/will not create a second agent/);
    expect(createFailureMessage(new ApiError(502, "http_502", "x"))).toMatch(/will not create a second agent/);
    expect(createFailureMessage(new ApiError(409, "name_taken", "That name is taken."))).toBe("That name is taken.");
  });
});

describe("managed state", () => {
  it("names every state in words, and leaves ready to the ordinary status", () => {
    expect(managedPill(info("ready"))).toBeNull();
    expect(managedPill(undefined)).toBeNull();
    expect(managedPill(info("provisioning"))).toEqual({ status: "processing", label: "Setting up" });
    expect(managedPill(info("stopped"))?.label).toBe("Stopped");
    expect(managedPill(info("failed"))).toEqual({ status: "failed", label: "Setup failed" });
    expect(managedPill(info("deleting"))?.label).toBe("Deleting");
    expect(managedPill(info("deleted"))?.label).toBe("Deleted");
  });

  it("offers only the runtime actions that fit the state", () => {
    expect(managedActions("ready")).toEqual(["stop", "restart"]);
    expect(managedActions("stopped")).toEqual(["start"]);
    expect(managedActions("failed")).toEqual(["retry"]);
    for (const s of ["provisioning", "starting", "stopping", "deleting", "deleted"] as const) expect(managedActions(s)).toEqual([]);
    expect(canDelete("failed")).toBe(true);
    expect(canDelete("deleting")).toBe(false);
    expect(canDelete("deleted")).toBe(false);
  });

  it("polls only while a managed agent is moving between states", () => {
    expect(isTransient(info("provisioning"))).toBe(true);
    expect(isTransient(info("ready"))).toBe(false);
    expect(refreshWhileSettingUp([agent("ready"), agent("stopped")])).toBe(0);
    expect(refreshWhileSettingUp([agent("ready"), agent("deleting")])).toBeGreaterThan(0);
    expect(refreshWhileSettingUp(agent("starting"))).toBeGreaterThan(0);
    expect(refreshWhileSettingUp(undefined)).toBe(0);
  });

  it("shows a support code beside plain words for a failure", () => {
    expect(managedErrorLine(info("ready"))).toBeNull();
    expect(managedErrorLine(info("failed", { error_code: "bootstrap_timeout" }))).toEqual({ text: "Setup stopped with an error.", code: "bootstrap_timeout" });
    expect(managedErrorLine(info("stopped", { error_code: "start_refused" }))?.code).toBe("start_refused");
  });

  it("recognises managed agents but never the orchestrator", () => {
    expect(isManaged({ adapter_type: "boat_managed", is_orchestrator: false })).toBe(true);
    expect(isManaged({ adapter_type: "boat_managed", is_orchestrator: true })).toBe(false);
    expect(isManaged({ adapter_type: "mailbox", is_orchestrator: false })).toBe(false);
  });

  it("falls back to a neutral colour for an unknown one", () => {
    expect(managedColor({ color: "coral" })).toBe("coral");
    expect(managedColor({ color: "chartreuse" })).toBe("slate");
    expect(managedColor(null)).toBe("slate");
  });
});

describe("managed edits", () => {
  const current = { name: "Scout", managed: { model_id: "demo-grok", color: "lime" } };

  it("sends only the fields that changed", () => {
    expect(managedPatch(current, { name: "Scout", model_id: "demo-grok", color: "lime" })).toEqual({});
    expect(managedPatch(current, { name: "  Scout  ", model_id: "demo-grok", color: "lime" })).toEqual({});
    expect(managedPatch(current, { name: "Scout 2", model_id: "demo-grok", color: "lime" })).toEqual({ name: "Scout 2" });
    expect(managedPatch(current, { name: "Scout", model_id: "demo-claude", color: "amber" })).toEqual({ model_id: "demo-claude", color: "amber" });
  });

  it("formats the monthly estimate", () => {
    expect(formatMonthly(13.14)).toBe("$13.14");
    expect(formatMonthly(20)).toBe("$20");
  });
});

describe("managed identity", () => {
  it("resolves to its own mark and label, and is never a product the user picks", () => {
    expect(resolveProduct({ adapter_type: "boat_managed" })).toBe("managed");
    expect(products.managed.label).toBe("Demarly agent");
    expect(resolveProduct({ adapter_type: "boat_managed", is_orchestrator: true })).toBe("demarly");
    expect(selectableProducts).not.toContain("managed");
    expect(resolveProduct({ adapter_type: "mailbox", link_kind: "claude" })).toBe("claude");
  });
});
