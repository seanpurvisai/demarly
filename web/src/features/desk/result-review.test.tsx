import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { Agent } from "@/features/agents/types";
import type { Handoff } from "@/features/handoffs/types";

import { ResultReview } from "./result-review";
import type { Entry, ReviewRequest } from "./types";

afterEach(cleanup);

const agent = (name: string, props: Partial<Agent> = {}) =>
  ({ id: name, name, status: "ready", where: "cloud", ...props }) as Agent;

const source: Entry = {
  id: "result", thread_id: "thread", seq: 7, author_type: "agent", author_id: "Writer", kind: "result",
  body: "The total is 42.", created_at: "2026-01-01T10:00:00Z",
  data: { handoff: { agent_name: "Writer", brief: "Calculate the total." } as Handoff },
};
const agents = [
  agent("Writer"), agent("Reviewer", { delivery_mode: "checks_when_asked" }),
  agent("Paused", { paused_at: "2026-01-01T10:00:00Z" }), agent("Router", { is_orchestrator: true }),
];
const send = () => screen.getByRole("button", { name: "Send for review" }) as HTMLButtonElement;
const selectReviewer = () => fireEvent.click(screen.getByRole("radio", { name: /Reviewer/ }));
const enter = (value: string) => fireEvent.change(screen.getByRole("textbox"), { target: { value } });

describe("asking one other agent", () => {
  it("shows eligible reviewers and sends only the selection, not a client-supplied result", async () => {
    const onSend = vi.fn().mockResolvedValue(undefined);
    const onClose = vi.fn();
    render(<ResultReview {...{ source, agents, onSend, onClose }} />);
    expect(screen.getAllByRole("radio")).toHaveLength(1);
    expect(send().disabled).toBe(true);
    selectReviewer();
    expect(screen.getByText(/when you ask them to check/)).toBeTruthy();
    expect(screen.queryByText("Calculate the total.")).toBeNull();
    enter("   ");
    expect(send().disabled).toBe(true);
    enter("  Check @Writer’s figure.  ");
    fireEvent.click(send());
    await waitFor(() => expect(onClose).toHaveBeenCalledOnce());
    expect(onSend).toHaveBeenCalledWith({
      agent_id: "Reviewer", result_id: "result", text: "Check @Writer’s figure.",
      request_id: expect.any(String), include_brief: false,
    });
  });

  it("previews clipped task text on request, preserves retries after reopening, and gives edits a new id", async () => {
    const long = { ...source, body: "a".repeat(8001), data: { handoff: {
      ...source.data.handoff, brief: "b".repeat(2000) + "hidden",
    } as Handoff } };
    const onSend = vi.fn<(request: ReviewRequest) => Promise<void>>().mockRejectedValue(new Error("Try again"));
    const props = { source: long, agents, onSend, onClose: vi.fn() };
    const view = render(<ResultReview {...props} />);
    expect(screen.getByText(/first 8,000/)).toBeTruthy();
    selectReviewer();
    fireEvent.click(screen.getByRole("checkbox", { name: /first 2,000/ }));
    expect(screen.getByText("b".repeat(2000))).toBeTruthy();
    expect(screen.queryByText(/hidden/)).toBeNull();
    enter("Verify this");
    fireEvent.click(send());
    expect((await screen.findByRole("alert")).textContent).toBe("Try again");
    const pending = onSend.mock.calls[0][0];
    expect(pending.include_brief).toBe(true);
    view.unmount();
    render(<ResultReview {...props} retry={pending} />);
    fireEvent.click(send());
    await screen.findByRole("alert");
    expect(onSend.mock.calls[1][0]).toEqual(pending);
    fireEvent.click(screen.getByRole("checkbox"));
    fireEvent.click(send());
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(3));
    expect(onSend.mock.calls[2][0].request_id).not.toBe(pending.request_id);
    expect(props.onClose).not.toHaveBeenCalled();
  });

  it("cannot submit to an agent that left the roster", () => {
    const onSend = vi.fn();
    const props = { source, agents, onSend, onClose: vi.fn() };
    const view = render(<ResultReview {...props} />);
    selectReviewer();
    enter("Check the total");
    view.rerender(<ResultReview {...props} agents={[agent("Someone else")]} />);
    expect(send().disabled).toBe(true);
    view.rerender(<ResultReview {...props} agents={[agent("Writer")]} />);
    expect(screen.getByText(/No other agent is available/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "View agents" }).getAttribute("href")).toBe("/agents");
    expect(onSend).not.toHaveBeenCalled();
  });
});
