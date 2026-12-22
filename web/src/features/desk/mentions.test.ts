import { describe, expect, it } from "vitest";

import type { Agent } from "@/features/agents/types";

import { filterAgents, findMentionQuery, hasBroadcastMention, insertMention, leadingMention, mentionHandle, suggestedAgents } from "./mentions";

const agent = (name: string, over: Partial<Agent> = {}): Agent => ({ id: name, name, title: "", is_orchestrator: false, status: "ready", ...over }) as Agent;
const roster = [agent("Relay", { is_orchestrator: true }), agent("Claude Code"), agent("Hermes"), agent("Hermes 2"), agent("Mailbox demo", { title: "Research" })];

describe("findMentionQuery", () => {
  it("finds the mention under the caret", () => {
    expect(findMentionQuery("ask @cla", 8)).toEqual({ start: 4, query: "cla" });
    expect(findMentionQuery("@", 1)).toEqual({ start: 0, query: "" });
  });
  it("ignores an @ inside a word or an address", () => {
    expect(findMentionQuery("mail me at sam@example", 23)).toBeNull();
  });
  it("closes once the caret has moved past a space", () => {
    expect(findMentionQuery("@hermes do it", 13)).toBeNull();
  });
  it("works mid-text with the caret right after the query", () => {
    expect(findMentionQuery("hi @he there", 6)).toEqual({ start: 3, query: "he" });
  });
});

describe("filterAgents", () => {
  it("leaves out the orchestrator and ranks exact then prefix matches first", () => {
    expect(filterAgents(roster, "").map((a) => a.name)).toEqual(["Claude Code", "Hermes", "Hermes 2", "Mailbox demo"]);
    expect(filterAgents(roster, "hermes").map((a) => a.name)).toEqual(["Hermes", "Hermes 2"]);
    expect(filterAgents(roster, "code").map((a) => a.name)).toEqual(["Claude Code"]);
    expect(filterAgents(roster, "research").map((a) => a.name)).toEqual(["Mailbox demo"]);
    expect(filterAgents(roster, "relay")).toEqual([]);
  });
});

describe("insertMention", () => {
  it("replaces the query with the handle and a space, and puts the caret after it", () => {
    const m = findMentionQuery("ask @cl please", 7)!;
    expect(insertMention("ask @cl please", m, "Claude Code")).toEqual({ text: "ask @Claude-Code please", caret: 17 });
  });
  it("adds a space at the end of the text", () => {
    const m = findMentionQuery("@he", 3)!;
    expect(insertMention("@he", m, "Hermes")).toEqual({ text: "@Hermes ", caret: 8 });
  });
  it("hyphenates names with spaces", () => {
    expect(mentionHandle("  Mailbox   demo ")).toBe("Mailbox-demo");
  });
});

describe("hasBroadcastMention", () => {
  it("recognizes either handle at the start or inline", () => {
    expect(hasBroadcastMention("@all, write a blurb")).toBe(true);
    expect(hasBroadcastMention("Write this, @Everyone.")).toBe(true);
  });
  it("leaves longer handles and email addresses alone", () => {
    expect(hasBroadcastMention("@all-hands review the draft")).toBe(false);
    expect(hasBroadcastMention("Send this to team@everyone.example")).toBe(false);
  });
});

describe("leadingMention", () => {
  it("matches names written with spaces, hyphens or underscores, ignoring case", () => {
    expect(leadingMention("@Claude Code fix it", roster)?.name).toBe("Claude Code");
    expect(leadingMention("@claude-code fix it", roster)?.name).toBe("Claude Code");
    expect(leadingMention("@claude_code, fix it", roster)?.name).toBe("Claude Code");
  });
  it("prefers the longest name and does not run on into a longer word", () => {
    expect(leadingMention("@Hermes 2 go", roster)?.name).toBe("Hermes 2");
    expect(leadingMention("@Hermes go", roster)?.name).toBe("Hermes");
    expect(leadingMention("@Hermesx go", roster)).toBeNull();
  });
  it("needs the @ at the start and never targets the orchestrator", () => {
    expect(leadingMention("tell @Hermes", roster)).toBeNull();
    expect(leadingMention("@Relay hello", roster)).toBeNull();
  });
});

describe("suggestedAgents", () => {
  it("offers only available direct recipients and excludes ambiguous or broadcast names", () => {
    const agents = [...roster, agent("CLAUDE_code"), agent("all"), agent("Everyone"), agent("x @all"),
      agent("Paper", { status: "paused" }), agent("Offline", { status: "offline" })];
    expect(suggestedAgents(agents).map((a) => a.name)).toEqual(["Hermes", "Hermes 2", "Mailbox demo"]);
  });

  it("keeps the first six eligible agents in roster order", () => {
    const agents = Array.from({ length: 9 }, (_, i) => agent("Agent " + i));
    expect(suggestedAgents(agents)).toEqual(agents.slice(0, 6));
  });
});
