import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { STOP_NOTE } from "@/features/handoffs/logic";
import type { Handoff } from "@/features/handoffs/types";

import { HandoffTicket } from "./handoff-ticket";

vi.mock("@/features/handoffs/agent-info", () => ({
  useAgentIndex: () => new Map(),
  agentLine: () => ({ name: "Writer", where: null, agent: null }),
}));
vi.mock("@/components/ui/toast", () => ({ useToast: () => ({ toast: vi.fn() }) }));

afterEach(cleanup);

const handoff = (over: Partial<Handoff>) =>
  ({
    id: "h", public_id: "HO-0001", display_id: "HO-0001", title: "Draft the note", state: "stop_requested",
    created_at: "2026-01-01T10:00:00Z", sent_at: "2026-01-01T10:00:00Z", finished_at: null, accepted_at: null,
    progress: { text: "Still drafting." }, question: null, error: null, status_note: STOP_NOTE, ...over,
  }) as Handoff;

describe("a ticket whose stop was requested", () => {
  it("shows one settled outcome instead of stale progress or a waiting note", () => {
    const error = "The run failed, so the stop did not cancel it.";
    render(<HandoffTicket handoff={handoff({ error, status_note: error })} />);
    expect(screen.getAllByText(error)).toHaveLength(1);
    expect(screen.getByText("Stop unconfirmed")).toBeTruthy();
    expect(screen.queryByText("Still drafting.")).toBeNull();
    expect(screen.queryByText(STOP_NOTE)).toBeNull();
  });

  it("keeps the may-still-be-working guidance while the outcome is uncertain", () => {
    render(<HandoffTicket handoff={handoff({})} />);
    expect(screen.getByText(STOP_NOTE)).toBeTruthy();
    expect(screen.getByText("Stopping")).toBeTruthy();
  });

  it("retains an unconfirmed outcome after the handoff closes", () => {
    const error = "The run completed, so the stop did not cancel it.";
    render(<HandoffTicket handoff={handoff({ state: "cancelled", error, status_note: error })} />);
    expect(screen.getAllByText(error)).toHaveLength(1);
    expect(screen.getByText("Stop unconfirmed")).toBeTruthy();
    expect(screen.queryByText(STOP_NOTE)).toBeNull();
  });
});
