import { describe, expect, it } from "vitest";

import { linkedPages, preparedConversation, replayDelay } from "./replay";
import type { Entry } from "./types";

const prompt: Entry = {
  id: "q", thread_id: "thread", seq: 1, kind: "user", author_type: "user", author_id: null,
  body: "What should we publish next?", data: { demo_replay: true }, created_at: "2026-01-01T09:00:00Z",
};
const ticket: Entry = { ...prompt, id: "t", seq: 2, kind: "handoff", author_type: "orchestrator", data: { handoff_id: "job" } };
const answer: Entry = { ...ticket, id: "a", seq: 3, kind: "result", author_type: "agent", body: "The interview." };

describe("prepared demo threads", () => {
  it("leaves regular threads alone, even when a later message carries the marker", () => {
    expect(preparedConversation([])).toBeNull();
    expect(preparedConversation([{ ...prompt, data: {} }, ticket, answer, prompt])).toBeNull();
    expect(preparedConversation([{ ...prompt, data: { demo_replay: "true" } }, ticket])).toBeNull();
    expect(preparedConversation([{ ...answer, data: { demo_replay: true } }, ticket])).toBeNull();
  });

  it("drops only the tickets that were answered", () => {
    const open: Entry = { ...ticket, id: "o", data: { handoff_id: "open" } };
    const approval: Entry = { ...ticket, id: "p", kind: "approval" };
    const entries = [prompt, ticket, answer, open, approval];
    expect(preparedConversation(entries)).toEqual([prompt, answer, open, approval]);
    expect(entries).toHaveLength(5);
  });

  it("keeps the tickets of failed and unfinished jobs", () => {
    const failed = { ...answer, data: { ...answer.data, outcome: "failed" } };
    expect(preparedConversation([prompt, ticket, failed])).toEqual([prompt, ticket, failed]);
    expect(preparedConversation([prompt, ticket])).toEqual([prompt, ticket]);
  });

  it("gives replies longer than prompts", () => {
    expect(replayDelay(answer)).toBeGreaterThan(replayDelay(prompt));
  });

  it("links only plain page ids with a title", () => {
    const good = { id: "abc-123", title: "Discovery call" };
    expect(linkedPages([good, null, { id: "..", title: "Up" }, { id: "b" }, { id: "../log", title: "Log" }])).toEqual([good]);
    expect(linkedPages(undefined)).toEqual([]);
  });
});
