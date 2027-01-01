import { describe, expect, it } from "vitest";

import { allowedActions, canWithdrawFromInbox, costLabel, elapsedLabel, elapsedMs, mergeEvents, resultText, settledStopOutcome, stopResultMessage, STOP_NOTE } from "./logic";
import type { Handoff, HandoffEvent } from "./types";

const base = {
  state: "working",
  question: null,
  acknowledged_at: null,
  sent_at: "2026-01-01T10:00:00Z",
  created_at: "2026-01-01T09:59:00Z",
  finished_at: null,
  cost_usd: null,
  cost_status: null,
  result: null,
} as unknown as Handoff;
const h = (over: Partial<Handoff>): Handoff => ({ ...base, ...over });

it("offers withdrawal for unaccepted mailbox work only", () => {
  expect(canWithdrawFromInbox({ state: "queued", accepted_at: null }, "mailbox")).toBe(true);
  expect(canWithdrawFromInbox({ state: "sent", accepted_at: null }, "mailbox")).toBe(true);
  expect(canWithdrawFromInbox({ state: "accepted", accepted_at: "2026-01-01T10:00:00Z" }, "mailbox")).toBe(false);
  expect(canWithdrawFromInbox({ state: "sent", accepted_at: null }, "runs_http")).toBe(false);
});

describe("allowed actions by state", () => {
  it("offers stop, follow-up and nothing else while work is open", () => {
    for (const state of ["queued", "sent", "accepted", "working"] as const) {
      const a = allowedActions(h({ state }), { can_cancel: true });
      expect(a).toMatchObject({ stop: true, followUp: true, answer: false, acknowledge: false, showStopNote: false });
    }
  });

  it("offers an answer, not a plain follow-up path, when a question is unanswered", () => {
    const question = { id: "q", text: "Which?", asked_at: null, answer: null, answered_at: null };
    expect(allowedActions(h({ state: "needs_input", question }), null)).toMatchObject({ answer: true, stop: true });
    expect(allowedActions(h({ state: "needs_input", question: { ...question, answer: "A" } }), null).answer).toBe(false);
  });

  it("says Stop is best effort unless the adapter can cancel", () => {
    expect(allowedActions(h({}), { can_cancel: true }).stopIsBestEffort).toBe(false);
    expect(allowedActions(h({}), { can_cancel: false }).stopIsBestEffort).toBe(true);
    expect(allowedActions(h({}), null).stopIsBestEffort).toBe(true);
  });

  it("after a stop request: no second Stop, no follow-up, and the honest sentence shows", () => {
    expect(allowedActions(h({ state: "stop_requested" }), { can_cancel: true })).toMatchObject({
      stop: false,
      followUp: false,
      showStopNote: true,
      stopIsBestEffort: true,
    });
    expect(STOP_NOTE).toBe("Stop requested. The agent may still be working in its own app.");
  });

  it("lets only failed or expired handoffs be acknowledged, once", () => {
    expect(allowedActions(h({ state: "failed" }), null).acknowledge).toBe(true);
    expect(allowedActions(h({ state: "expired" }), null).acknowledge).toBe(true);
    expect(allowedActions(h({ state: "failed", acknowledged_at: "2026-01-01T11:00:00Z" }), null).acknowledge).toBe(false);
    expect(allowedActions(h({ state: "done" }), null)).toMatchObject({ acknowledge: false, stop: false, followUp: false });
    expect(allowedActions(h({ state: "cancelled" }), null)).toMatchObject({ acknowledge: false, stop: false });
  });
});

describe("elapsed time", () => {
  const t = (iso: string) => new Date(iso).getTime();
  it("runs from sent to now while open", () => {
    expect(elapsedMs(h({}), t("2026-01-01T10:03:05Z"))).toBe(185_000);
    expect(elapsedLabel(h({}), t("2026-01-01T10:03:05Z"))).toBe("3 min 05 s");
  });
  it("stops at the finish time once closed", () => {
    const done = h({ state: "done", finished_at: "2026-01-01T10:01:30Z" });
    expect(elapsedMs(done, t("2026-01-01T18:00:00Z"))).toBe(90_000);
  });
  it("starts at created_at when it was never sent, and never goes negative", () => {
    const queued = h({ state: "queued", sent_at: null });
    expect(elapsedMs(queued, t("2026-01-01T10:00:00Z"))).toBe(60_000);
    expect(elapsedMs(queued, t("2026-01-01T09:00:00Z"))).toBe(0);
  });
});

describe("cost wording", () => {
  it("never shows a missing cost as zero", () => {
    expect(costLabel(h({ cost_usd: null, cost_status: "unknown" }))).toBe("cost not reported");
    expect(costLabel(h({ cost_usd: null, cost_status: null }))).toBe("cost not reported");
    expect(costLabel(h({ cost_usd: 0, cost_status: "unknown" }))).toBe("cost not reported");
  });
  it("states reported and estimated costs as such", () => {
    expect(costLabel(h({ cost_usd: 0.0042, cost_status: "reported" }))).toBe("$0.0042 (reported)");
    expect(costLabel(h({ cost_usd: 1.2, cost_status: "estimated" }))).toBe("about $1.20 (estimated)");
    expect(costLabel(h({ cost_usd: 0, cost_status: "reported" }))).toBe("$0.00 (reported)");
  });
});

describe("events and results", () => {
  const ev = (seq: number, text = ""): HandoffEvent => ({ id: `e${seq}`, handoff_id: "h", seq, kind: "assistant", data: { text }, created_at: "" });
  it("merges events by seq, oldest first, newest copy wins", () => {
    const merged = mergeEvents([ev(1), ev(3)], [ev(2), ev(3, "again")]);
    expect(merged.map((e) => e.seq)).toEqual([1, 2, 3]);
    expect(merged[2].data.text).toBe("again");
  });
  it("reads the result text from summary or text", () => {
    expect(resultText(h({ result: { summary: "S", text: "T" } }))).toBe("S");
    expect(resultText(h({ result: { text: "T" } }))).toBe("T");
    expect(resultText(h({ result: null }))).toBe("");
  });
});

describe("a stop that did not take", () => {
  const error = "The run completed, so the stop did not cancel it.";
  const ended = { display_id: "HO-0001", error, status_note: error };

  it("reports the outcome while stopping and after the handoff closes", () => {
    for (const state of ["stop_requested", "cancelled"] as const) {
      expect(settledStopOutcome(h({ ...ended, state }))).toBe(error);
      expect(stopResultMessage(h({ ...ended, state }))).toBe(error);
    }
  });

  it("keeps pending and confirmed stops as they were", () => {
    const pending = h({ display_id: "HO-0001", state: "stop_requested", error: null, status_note: STOP_NOTE });
    expect(settledStopOutcome(pending)).toBeNull();
    expect(stopResultMessage(pending)).toBe(STOP_NOTE);
    const confirmed = h({ ...ended, state: "cancelled", status_note: "Stopped. The agent acknowledged." });
    expect(settledStopOutcome(confirmed)).toBeNull();
    expect(stopResultMessage(confirmed)).toBe("Stopped. The agent acknowledged.");
  });

  it("keeps the timeout warning if a stop dialog outlives the acknowledgement window", () => {
    const status_note = "Stopped. The agent did not acknowledge, so it may still be working in its own app.";
    const closed = h({ display_id: "HO-0001", state: "cancelled", error: null, status_note });
    expect(stopResultMessage(closed)).toBe(status_note);
  });

  it("does not claim to have stopped work that had already ended", () => {
    expect(stopResultMessage(h({ display_id: "HO-0001", state: "done" }))).toBe("HO-0001 had already finished");
    expect(stopResultMessage(h({ ...ended, state: "failed" }))).toBe("HO-0001 had already failed");
  });
});
