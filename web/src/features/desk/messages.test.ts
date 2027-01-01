import { describe, expect, it } from "vitest";

import type { Handoff } from "@/features/handoffs/types";

import { handoffFor, lastSeq, openHandoffs, replyTargets, optimisticEntry, transcriptReducer, emptyTranscript, type TranscriptState } from "./messages";
import type { Message } from "./types";

const msg = (seq: number, over: Partial<Message> = {}): Message => ({
  id: `m${seq}`,
  thread_id: "t1",
  seq,
  kind: "orchestrator",
  author_type: "orchestrator",
  author_id: null,
  body: `body ${seq}`,
  data: {},
  created_at: "2026-01-01T10:00:00Z",
  ...over,
});

const handoff = (over: Partial<Handoff> = {}): Handoff =>
  ({ id: "h1", agent_id: "agent", state: "working", open: true, state_version: 2, last_event_seq: 3, created_at: "2026-01-01T10:00:00Z", ...over }) as Handoff;

const run = (actions: Parameters<typeof transcriptReducer>[1][], start: TranscriptState = emptyTranscript) =>
  actions.reduce(transcriptReducer, start);

describe("transcript reducer", () => {
  it("orders stored messages by seq whatever order they arrive in", () => {
    const s = run([{ type: "message", message: msg(3) }, { type: "message", message: msg(1) }, { type: "message", message: msg(2) }]);
    expect(s.entries.map((e) => e.seq)).toEqual([1, 2, 3]);
  });

  it("dedupes by id and keeps the fresher copy", () => {
    const s = run([
      { type: "load", messages: [msg(1), msg(2)] },
      { type: "message", message: msg(2, { body: "edited" }) },
      { type: "message", message: msg(2, { body: "edited" }) },
    ]);
    expect(s.entries).toHaveLength(2);
    expect(s.entries[1].body).toBe("edited");
  });

  it("keeps the user's unconfirmed entries after stored ones", () => {
    const local = optimisticEntry("t1", "hello", "local:a");
    const s = run([{ type: "optimistic", entry: local }, { type: "message", message: msg(5) }]);
    expect(s.entries.map((e) => e.id)).toEqual(["m5", "local:a"]);
  });

  it("replaces an optimistic entry with the stored message once the POST answers", () => {
    const local = optimisticEntry("t1", "hello", "local:a");
    const stored = msg(4, { kind: "user", author_type: "user", body: "hello" });
    const s = run([{ type: "optimistic", entry: local }, { type: "confirm", localId: "local:a", message: stored }]);
    expect(s.entries).toHaveLength(1);
    expect(s.entries[0]).toMatchObject({ id: "m4", seq: 4 });
  });

  it("drops the optimistic copy when the stream delivers the message first, then the POST answer adds nothing", () => {
    const local = optimisticEntry("t1", "hello", "local:a");
    const stored = msg(4, { kind: "user", author_type: "user", body: "hello" });
    const s = run([
      { type: "optimistic", entry: local },
      { type: "message", message: stored },
      { type: "confirm", localId: "local:a", message: stored },
    ]);
    expect(s.entries.map((e) => e.id)).toEqual(["m4"]);
  });

  it("keeps a pending chat when a directed review with the same text arrives", () => {
    const local = optimisticEntry("t1", "Check this", "local:a");
    const review = msg(4, {
      kind: "user", author_type: "user", body: "Check this",
      data: { review: {
        agent_id: "a", result_id: "m3", request_id: "r", include_brief: false, reviewer: "Scout",
        source: { agent: "Hermes", handoff: "ho_1", truncated: false },
      } },
    });
    const state = run([{ type: "optimistic", entry: local }, { type: "message", message: review }]);
    expect(state.entries.map((e) => e.id)).toEqual(["m4", "local:a"]);
  });

  it("does not drop a pending entry because an older message has the same words", () => {
    const old = msg(1, { kind: "user", author_type: "user", body: "yes" });
    const local = optimisticEntry("t1", "yes", "local:a");
    const s = run([{ type: "message", message: old }, { type: "optimistic", entry: local }, { type: "message", message: old }]);
    expect(s.entries.map((e) => e.id)).toEqual(["m1", "local:a"]);
  });

  it("marks a failed send, keeps its text and lets it be retried or discarded", () => {
    const local = optimisticEntry("t1", "hello", "local:a");
    let s = run([{ type: "optimistic", entry: local }, { type: "fail", localId: "local:a", error: "offline" }]);
    expect(s.entries[0]).toMatchObject({ failed: "offline", pending: false, body: "hello" });
    s = run([{ type: "retry", localId: "local:a" }], s);
    expect(s.entries[0]).toMatchObject({ pending: true, failed: undefined });
    s = run([{ type: "discard", localId: "local:a" }], s);
    expect(s.entries).toHaveLength(0);
  });

  it("a failed local entry is not mistaken for the stored copy of a later message", () => {
    const local = optimisticEntry("t1", "hello", "local:a");
    const stored = msg(4, { kind: "user", author_type: "user", body: "hello" });
    const s = run([{ type: "optimistic", entry: local }, { type: "fail", localId: "local:a", error: "x" }, { type: "message", message: stored }]);
    expect(s.entries.map((e) => e.id)).toEqual(["m4", "local:a"]);
  });

  it("reports the highest stored seq", () => {
    const s = run([{ type: "load", messages: [msg(1), msg(7), msg(3)] }, { type: "optimistic", entry: optimisticEntry("t1", "x") }]);
    expect(lastSeq(s.entries)).toBe(7);
  });
});

describe("choice cards", () => {
  it("a resolved update replaces the card's data without moving it", () => {
    const card = msg(2, { kind: "choice", data: { candidates: [], brief: "b" } });
    let s = run([{ type: "load", messages: [msg(1), card, msg(3)] }]);
    s = run([{ type: "choice", messageId: "m2", data: { resolved: true, agent_id: "a1", handoff_id: "ho_1" } }], s);
    expect(s.entries.map((e) => e.id)).toEqual(["m1", "m2", "m3"]);
    expect(s.entries[1].data).toMatchObject({ brief: "b", resolved: true, agent_id: "a1", handoff_id: "ho_1" });
  });

  it("an unsequenced message update with the same id replaces the stored card", () => {
    const card = msg(2, { kind: "choice", data: { candidates: [] } });
    const s = run([{ type: "load", messages: [card] }, { type: "message", message: { ...card, data: { candidates: [], resolved: true } } }]);
    expect(s.entries).toHaveLength(1);
    expect(s.entries[0].data.resolved).toBe(true);
  });
});

describe("live handoffs", () => {
  it("takes a handoff snapshot from a message, then newer ones from events, never older ones", () => {
    const withSnapshot = msg(1, { kind: "handoff", data: { handoff_id: "h1", handoff: handoff() } });
    let s = run([{ type: "load", messages: [withSnapshot] }]);
    expect(s.handoffs.h1.state).toBe("working");
    s = run([{ type: "handoff", handoff: handoff({ state: "done", open: false, last_event_seq: 6, state_version: 4 }) }], s);
    expect(s.handoffs.h1.state).toBe("done");
    s = run([{ type: "handoff", handoff: handoff({ state: "working", last_event_seq: 4 }) }], s);
    expect(s.handoffs.h1.state).toBe("done");
  });

  it("a later load does not roll a live handoff back to an older snapshot", () => {
    let s = run([{ type: "handoff", handoff: handoff({ state: "done", open: false, last_event_seq: 6 }) }]);
    s = run([{ type: "load", messages: [msg(1, { kind: "handoff", data: { handoff_id: "h1", handoff: handoff() } })] }], s);
    expect(handoffFor(s.entries[0], s.handoffs)?.state).toBe("done");
  });

  it("lists open handoffs newest first", () => {
    const s = run([
      { type: "handoff", handoff: handoff({ id: "a", created_at: "2026-01-01T10:00:00Z" }) },
      { type: "handoff", handoff: handoff({ id: "b", created_at: "2026-01-01T11:00:00Z" }) },
      { type: "handoff", handoff: handoff({ id: "c", open: false, state: "done" }) },
    ]);
    expect(openHandoffs(s.handoffs).map((h) => h.id)).toEqual(["b", "a"]);
  });

  it("chooses the oldest question or newest active handoff for one agent", () => {
    const q = (asked: string) => ({ id: "q", text: "?", asked_at: asked, answer: null, answered_at: null });
    const s = run([
      { type: "handoff", handoff: handoff({ id: "a", created_at: "2026-01-01T10:00:00Z" }) },
      { type: "handoff", handoff: handoff({ id: "b", created_at: "2026-01-01T11:00:00Z" }) },
    ]);
    expect(replyTargets(s.handoffs)[0]?.id).toBe("b");
    const asking = run(
      [
        { type: "handoff", handoff: handoff({ id: "c", state: "needs_input", question: q("2026-01-01T12:00:00Z"), created_at: "2026-01-01T09:00:00Z" }) },
        { type: "handoff", handoff: handoff({ id: "d", state: "needs_input", question: q("2026-01-01T11:30:00Z"), created_at: "2026-01-01T09:30:00Z" }) },
      ],
      s,
    );
    expect(replyTargets(asking.handoffs)[0]?.id).toBe("d");
  });

  it("offers all plausible recipients and narrows a direct reply to the named agent", () => {
    const a = handoff({ id: "a", agent_id: "scout", state: "needs_input" });
    const b = handoff({ id: "b", agent_id: "forge", state: "needs_input" });
    const c = handoff({ id: "c", agent_id: "quill" });
    const d = handoff({ id: "d", agent_id: "quill", state: "queued", created_at: "2026-01-02T00:00:00Z" });
    expect(replyTargets({ a, b, c, d })).toEqual([a, b]);
    expect(replyTargets({ a, b, c, d }, "forge")).toEqual([b]);
    expect(replyTargets({ a, b, c, d }, "quill")).toEqual([c]);
    expect(replyTargets({ a, b, c, d }, "other")).toEqual([]);
    expect(replyTargets({ a, c })).toEqual([a]);
    expect(replyTargets({ c, d })).toEqual([c]);
    expect(replyTargets({ c, a: handoff({ agent_id: "scout" }) })).toHaveLength(2);
    expect(replyTargets({ a: handoff({ agent_id: null }) })).toEqual([]);
  });

  it("does not offer a handoff whose stop was requested", () => {
    const s = run([{ type: "handoff", handoff: handoff({ id: "a", state: "stop_requested" }) }]);
    expect(replyTargets(s.handoffs)).toEqual([]);
  });
});
