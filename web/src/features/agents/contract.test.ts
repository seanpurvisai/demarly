import { describe, expect, it } from "vitest";

import { WHERE_MAP_LABEL, activitySummary } from "./contract";
import {
  KINDS,
  buildOrg,
  capabilityWords,
  cleanConfig,
  descendantIds,
  fillToken,
  flattenOrg,
  humaniseAction,
  initialConfigValues,
  kindAvailability,
  kindInfo,
  linkStatusPill,
  missingRequired,
  secretsPayload,
  tokenStatus,
  wakeEdit,
} from "./contract";
import type { AdapterInfo, Agent, ConfigField } from "./types";

const base = {
  public_id: "agt_x", link_id: null, title: "", capabilities: "", is_orchestrator: false, status: "ready" as const,
  adapter_type: "mailbox" as const, adapter_config: {}, adapter_capabilities: null, where: "cloud" as const,
  position: null, secret_names: [], paused_at: null, last_seen_at: null, created_at: "2026-01-01T00:00:00Z",
};
const mk = (id: string, reports_to: string | null, extra: Partial<Agent> = {}): Agent => ({ ...base, id, name: id, reports_to, ...extra });

describe("buildOrg", () => {
  it("builds the forest with the orchestrator first and children by name", () => {
    const org = buildOrg([mk("b", "root"), mk("a", "root"), mk("root", null, { is_orchestrator: true, name: "Relay" })]);
    expect(org).toHaveLength(1);
    expect(org[0].reports.map((r) => r.id)).toEqual(["a", "b"]);
  });
  it("breaks a reporting loop instead of dropping agents", () => {
    const org = buildOrg([mk("x", "y"), mk("y", "x")]);
    expect(flattenOrg(org).map((n) => n.id).sort()).toEqual(["x", "y"]);
  });
  it("finds descendants, so they cannot be picked as manager", () => {
    const agents = [mk("r", null), mk("a", "r"), mk("b", "a"), mk("c", "r")];
    expect([...descendantIds(agents, "a")].sort()).toEqual(["a", "b"]);
  });
});

describe("kinds and capabilities", () => {
  it("covers every link kind once", () => {
    expect(KINDS.map((k) => k.kind).sort()).toEqual(["bridge", "chatgpt", "claude", "custom", "grok", "hermes", "muse", "openclaw"]);
    expect(kindInfo("hermes").adapter).toBe("runs_http");
  });
  it("disables only the bridge kind while its adapter is missing", () => {
    const adapters: AdapterInfo[] = [
      { type: "mailbox", installed: true, capabilities: null, config_schema: [] },
      { type: "runs_http", installed: false, capabilities: null, config_schema: [] },
      { type: "bridge", installed: false, capabilities: null, config_schema: [] },
      { type: "openclaw_gateway", installed: false, capabilities: null, config_schema: [] },
    ];
    expect(kindAvailability(kindInfo("claude"), adapters).available).toBe(true);
    expect(kindAvailability(kindInfo("hermes"), adapters).available).toBe(true);
    expect(kindAvailability(kindInfo("bridge"), adapters)).toEqual({ available: false, reason: "Not on this API" });
    expect(kindAvailability(kindInfo("bridge"), undefined)).toEqual({ available: false, reason: "Checking" });
    const installed = adapters.map((a) => (a.type === "bridge" ? { ...a, installed: true } : a));
    expect(kindAvailability(kindInfo("bridge"), installed).available).toBe(true);
    expect(kindAvailability(kindInfo("hermes"), undefined).available).toBe(true);
  });
  it("states capability flags as words", () => {
    const caps = { can_wake: false, can_stream: false, can_cancel: false, reports_cost: true, keeps_session: false, can_ask: true };
    const words = capabilityWords(caps);
    expect(words.find((w) => w.label === "can be stopped")?.value).toBe("no");
    expect(words.find((w) => w.label === "reports cost")?.value).toBe("yes");
    expect(capabilityWords(null).every((w) => w.value === "unknown")).toBe(true);
  });
});

describe("config form helpers", () => {
  const schema: ConfigField[] = [
    { key: "base_url", label: "Address", type: "url", required: true },
    { key: "api_key", label: "Key", type: "secret", required: true },
    { key: "timeout", label: "Timeout", type: "number", required: false, default: 30 },
    { key: "stream", label: "Stream", type: "boolean", required: false },
  ];
  it("builds initial values from defaults and saved config, never secrets", () => {
    expect(initialConfigValues(schema, { base_url: "https://a" })).toEqual({ base_url: "https://a", timeout: 30, stream: false });
  });
  it("cleans empties and numbers before sending", () => {
    expect(cleanConfig(schema, { base_url: "https://a", timeout: "45", stream: false, api_key: "x", extra: 1 })).toEqual({ base_url: "https://a", timeout: 45, stream: false });
  });
  it("counts a stored secret as filled and a cleared one as missing", () => {
    const cfg = { values: { base_url: "https://a" }, secrets: {} };
    expect(missingRequired(schema, cfg, ["api_key"])).toEqual([]);
    expect(missingRequired(schema, cfg, [])).toEqual(["Key"]);
    expect(missingRequired(schema, { ...cfg, secrets: { api_key: null } }, ["api_key"])).toEqual(["Key"]);
    expect(missingRequired(schema, { ...cfg, secrets: { api_key: "new" } }, [])).toEqual([]);
  });
  it("sends only typed or cleared secrets", () => {
    expect(secretsPayload({ values: {}, secrets: {} })).toBeUndefined();
    expect(secretsPayload({ values: {}, secrets: { a: "x", b: null, c: "" } })).toEqual({ a: "x", b: null });
  });
});

describe("wakeEdit", () => {
  it("sends nothing when untouched", () => {
    expect(wakeEdit({ url: "https://a.example/w", has_key: true }, "https://a.example/w", "")).toEqual({ ok: true, patch: {} });
    expect(wakeEdit(null, "", "")).toEqual({ ok: true, patch: {} });
  });
  it("removes the wake when the URL is cleared", () => {
    expect(wakeEdit({ url: "https://a.example/w", has_key: true }, "", "")).toEqual({ ok: true, patch: { wake: null } });
  });
  it("needs the key again when the URL changes", () => {
    expect(wakeEdit({ url: "https://a.example/w", has_key: true }, "https://b.example/w", "").ok).toBe(false);
    expect(wakeEdit({ url: "https://a.example/w", has_key: true }, "https://b.example/w", "k")).toEqual({
      ok: true,
      patch: { wake: { url: "https://b.example/w", key: "k" } },
    });
  });
  it("rejects a non-http URL", () => {
    expect(wakeEdit(null, "javascript:alert(1)", "k").ok).toBe(false);
  });
});

describe("small helpers", () => {
  it("maps link and token states to words", () => {
    expect(linkStatusPill("active").label).toBe("Active");
    expect(linkStatusPill("revoked").label).toBe("Revoked");
    const now = new Date("2026-06-01T00:00:00Z");
    expect(tokenStatus({ revoked_at: null, expires_at: null }, now).label).toBe("Active");
    expect(tokenStatus({ revoked_at: null, expires_at: "2026-05-01T00:00:00Z" }, now).label).toBe("Expired");
    expect(tokenStatus({ revoked_at: "2026-05-01T00:00:00Z", expires_at: null }, now).label).toBe("Revoked");
  });
  it("fills the token placeholder only when there is a secret", () => {
    expect(fillToken("Bearer <TOKEN> and <TOKEN>", "abc")).toBe("Bearer abc and abc");
    expect(fillToken("Bearer <TOKEN>", null)).toBe("Bearer <TOKEN>");
  });
  it("words activity rows", () => {
    expect(humaniseAction("link.created")).toBe("Link created");
    expect(activitySummary({ action: "mcp.call", entity_type: "link", details: { tool: "kb_search" } })).toEqual({ title: "Mcp call", detail: "kb_search" });
  });
});

describe("write policy", () => {
  it("creates links that require approval and says so in one line", async () => {
    const { WRITE_POLICY_NOTE, WRITE_POLICY_ON_CREATE } = await import("./contract");
    expect(WRITE_POLICY_ON_CREATE).toBe("require_approval");
    expect(WRITE_POLICY_NOTE).toBe("Every write to your apps waits for your approval.");
  });
});

describe("WHERE_MAP_LABEL", () => {
  it("names where an agent runs, exactly", () => {
    expect(WHERE_MAP_LABEL).toEqual({ cloud: "Cloud VM", your_machine: "Your Server", local_harness: "Local Machine", terminal: "Terminal" });
  });
});
