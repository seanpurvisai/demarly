import { describe, expect, it } from "vitest";

import {
  approvalHeadline,
  approvalStatusView,
  defaultGrant,
  formatValue,
  grantCapNote,
  grantCell,
  groupToolkits,
  normalizeCategories,
  filterToolkits,
  groupToolsByRisk,
  humaniseKey,
  indexGrants,
  previewPayload,
  resolveGrant,
  toolAccessSummary,
  toolsOnForMode,
} from "./logic";
import type { Approval, Grant, Tool, Toolkit } from "./types";

const tool = (slug: string, risk: Tool["risk"], name = slug): Tool => ({ slug, name, description: "", risk, enabled: true });

describe("grant cells", () => {
  it("labels connector modes", () => {
    const base = { resource_type: "connector" as const, tools: null, explicit: true };
    expect(grantCell({ ...base, mode: "none" }).label).toBe("No access");
    expect(grantCell({ ...base, mode: "read" }).label).toBe("Read");
    expect(grantCell({ ...base, mode: "read_write" }).label).toBe("Read and write");
    expect(grantCell({ ...base, mode: "custom", tools: ["a", "b"] }).label).toBe("Custom, 2 tools");
    expect(grantCell({ ...base, mode: "custom", tools: ["a"] }).label).toBe("Custom, 1 tool");
    expect(grantCell({ ...base, mode: "custom", tools: null }).label).toBe("Custom, 0 tools");
  });

  it("labels knowledge modes", () => {
    const base = { resource_type: "knowledge" as const, tools: null, explicit: true };
    expect(grantCell({ ...base, mode: "propose" }).label).toBe("Propose edits");
    expect(grantCell({ ...base, mode: "read" }).label).toBe("Read");
    expect(grantCell({ ...base, mode: "none" }).label).toBe("No access");
  });

  it("flags defaulted cells", () => {
    expect(grantCell({ resource_type: "connector", mode: "read", tools: null, explicit: false }).isDefault).toBe(true);
    expect(grantCell({ resource_type: "connector", mode: "read", tools: null, explicit: true }).isDefault).toBe(false);
  });

  it("defaults: connectors read, knowledge follows scopes", () => {
    const link = { id: "l1", scopes: ["kb:read", "connectors:read"] as never[] };
    expect(defaultGrant(link, "connector", "gmail")).toMatchObject({ mode: "read", explicit: false });
    expect(defaultGrant(link, "knowledge", "all").mode).toBe("read");
    expect(defaultGrant({ id: "l2", scopes: ["kb:read", "kb:write"] }, "knowledge", "all").mode).toBe("propose");
    expect(defaultGrant({ id: "l3", scopes: [] }, "knowledge", "all").mode).toBe("none");
    expect(defaultGrant({ id: "l3", scopes: ["kb:read"] }, "connector", "gmail").mode).toBe("none");
  });

  it("prefers an explicit grant over the default", () => {
    const grants: Grant[] = [{ link_id: "l1", resource_type: "connector", resource_key: "gmail", mode: "read_write", tools: null, explicit: true }];
    const idx = indexGrants(grants);
    const link = { id: "l1", scopes: ["connectors:read"] as never[] };
    expect(resolveGrant(idx, link, "connector", "gmail").mode).toBe("read_write");
    expect(resolveGrant(idx, link, "connector", "slack")).toMatchObject({ mode: "read", explicit: false });
  });

  it("explains when the connector cap blocks writes", () => {
    expect(grantCapNote({ name: "Gmail", tool_mode: "read" }, "read_write")).toContain("read only");
    expect(grantCapNote({ name: "Gmail", tool_mode: "read_write" }, "read_write")).toBeNull();
    expect(grantCapNote(undefined, "custom")).toBeNull();
  });
});

describe("tools by risk", () => {
  const tools = [tool("del", "destructive", "Delete event"), tool("w", "write", "Create event"), tool("r2", "read", "List events"), tool("r1", "read", "Get event")];

  it("orders read, write, destructive and sorts by name", () => {
    const groups = groupToolsByRisk(tools);
    expect(groups.map((g) => g.risk)).toEqual(["read", "write", "destructive"]);
    expect(groups[0].tools.map((t) => t.slug)).toEqual(["r1", "r2"]);
  });

  it("omits empty groups and treats unknown risk as write", () => {
    expect(groupToolsByRisk([tool("a", "read")]).map((g) => g.risk)).toEqual(["read"]);
    const odd = { ...tool("x", "read"), risk: "mystery" } as unknown as Tool;
    expect(groupToolsByRisk([odd])[0].risk).toBe("write");
  });

  it("works out which tools a mode turns on", () => {
    expect([...toolsOnForMode(tools, "read", new Set())].sort()).toEqual(["r1", "r2"]);
    expect([...toolsOnForMode(tools, "read_write", new Set())].sort()).toEqual(["r1", "r2", "w"]);
    expect([...toolsOnForMode(tools, "custom", new Set(["del"]))]).toEqual(["del"]);
  });

  it("summarises access on a connection", () => {
    expect(toolAccessSummary({ tool_mode: "read", tools: null })).toBe("Read only");
    expect(toolAccessSummary({ tool_mode: "read_write", tools: null })).toBe("Read and write");
    expect(toolAccessSummary({ tool_mode: "custom", tools: ["a", "b", "c"] })).toBe("Custom, 3 tools");
  });

  const t = (key: string, category: string): Toolkit => ({
    key, name: key, description: "", category, logo_url: null, auth: "oauth",
    connection_id: null, available: false, featured: false,
  });

  it("groups toolkits by category with Other last", () => {
    const groups = groupToolkits([t("zeta", "Other"), t("slack", "Chat"), t("gmail", "Email"), t("discord", "Chat")]);
    expect(groups.map((g) => g.category)).toEqual(["Chat", "Email", "Other"]);
    expect(groups[0].toolkits.map((x) => x.key)).toEqual(["discord", "slack"]);
  });

  it("combines name, category or description search with the selected category", () => {
    const apps = [t("slack", "Chat"), { ...t("gmail", "Email"), description: "Find meeting notes" }];
    expect(filterToolkits(apps, " GMAIL ", "")).toEqual([apps[1]]);
    expect(filterToolkits(apps, "chat", "")).toEqual([apps[0]]);
    expect(filterToolkits(apps, "meeting", "Email")).toEqual([apps[1]]);
    expect(filterToolkits(apps, "meeting", "Chat")).toEqual([]);
  });
});

describe("payload preview", () => {
  it("splits toolkit, tool and arguments", () => {
    const p = previewPayload({ toolkit: "gmail", tool: "GMAIL_SEND_EMAIL", arguments: { to_email: "a@b.co", subject: "Hi", cc: ["x@y.z", "q@r.s"] } });
    expect(p.toolkit).toBe("gmail");
    expect(p.tool).toBe("GMAIL_SEND_EMAIL");
    expect(p.args.map((a) => [a.label, a.value])).toEqual([
      ["To email", "a@b.co"],
      ["Subject", "Hi"],
      ["Cc", "x@y.z, q@r.s"],
    ]);
  });

  it("collapses long values and long line counts", () => {
    const long = "x".repeat(400);
    const [a] = previewPayload({ arguments: { body: long } }).args;
    expect(a.collapsible).toBe(true);
    expect(a.preview.length).toBeLessThan(long.length);
    expect(a.preview.endsWith("…")).toBe(true);
    expect(a.value).toBe(long);
    const [b] = previewPayload({ arguments: { body: "1\n2\n3\n4\n5\n6" } }).args;
    expect(b.collapsible).toBe(true);
    expect(b.preview.split("\n")).toHaveLength(4);
    const [c] = previewPayload({ arguments: { body: "short" } }).args;
    expect(c.collapsible).toBe(false);
  });

  it("formats odd values and tolerates a missing payload", () => {
    expect(formatValue(null)).toBe("(empty)");
    expect(formatValue(42)).toBe("42");
    expect(formatValue(false)).toBe("false");
    expect(formatValue({ a: 1 })).toBe('{"a":1}');
    expect(previewPayload(undefined)).toEqual({ toolkit: null, tool: null, args: [] });
    expect(humaniseKey("calendarId")).toBe("Calendar id");
    expect(humaniseKey("to_email")).toBe("To email");
  });

  it("shows the whole payload when there is no arguments key", () => {
    const p = previewPayload({ toolkit: "slack", tool: "SLACK_POST", channel: "#ops" });
    expect(p.args.map((a) => a.label)).toEqual(["Channel"]);
  });
});

describe("approval wording", () => {
  const base: Approval = {
    id: "1", public_id: "AP-1", kind: "connector_write", title: "t", summary: "Send email via Gmail to ana@x.co", payload: {},
    status: "pending", result: null, error: null, link_id: null, link_label: null, agent_id: null, handoff_id: null,
    created_at: "2026-01-01T00:00:00Z", decided_at: null,
  };

  it("uses the summary for writes and 'An agent asked for' for requests", () => {
    expect(approvalHeadline(base)).toBe("Send email via Gmail to ana@x.co");
    expect(approvalHeadline({ ...base, kind: "connector_request", payload: { toolkit: "notion" } })).toBe("An agent asked for Notion");
  });

  it("maps statuses to words with a glyph key", () => {
    expect(approvalStatusView(base)).toEqual({ status: "needs_you", label: "Waiting for you" });
    expect(approvalStatusView({ ...base, status: "executed" }).label).toBe("Done");
    expect(approvalStatusView({ ...base, status: "failed" }).status).toBe("failed");
    expect(approvalStatusView({ ...base, status: "rejected", kind: "connector_request" }).label).toBe("Dismissed");
  });
});

describe("normalizeCategories", () => {
  it("merges lowercase slugs into catalogue names and sentence-cases the rest", () => {
    const apps = [
      { key: "a", category: "Communication" },
      { key: "b", category: "communication" },
      { key: "c", category: "sales" },
      { key: "d", category: "CRM and sales" },
      { key: "e", category: "productivity" },
      { key: "f", category: "" },
    ];
    expect(normalizeCategories(apps).map((a) => a.category)).toEqual([
      "Communication", "Communication", "CRM and sales", "CRM and sales", "Productivity", "Other",
    ]);
  });
});

describe("writePolicyLabel", () => {
  it("shows the stored value truthfully, including links saved with allow", async () => {
    const { writePolicyLabel } = await import("./logic");
    expect(writePolicyLabel("require_approval")).toBe("Writes need your approval");
    expect(writePolicyLabel("allow")).toBe("Writes run without asking");
    expect(writePolicyLabel(undefined)).toBe("Writes need your approval");
  });
});
