import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { AgentList } from "./agent-list";
import { AgentLogo } from "./agent-logo";
import { agentLocation, teamSummary } from "./team";
import { FirstAgent } from "./team-overview";
import type { Agent } from "./types";
import { tileFor } from "./wizard/connect-model";

afterEach(cleanup);

function agent(id: string, extra: Partial<Agent> = {}): Agent {
  return {
    id, name: id, public_id: `agt_${id}`, link_id: null, title: "", capabilities: "", is_orchestrator: false,
    status: "ready", adapter_type: "mailbox", adapter_config: {}, adapter_capabilities: null, where: "cloud",
    position: null, secret_names: [], paused_at: null, last_seen_at: null, created_at: "2026-01-01T00:00:00Z",
    reports_to: null, ...extra,
  };
}
const root = agent("Marley", { is_orchestrator: true, status: "working" });

describe("agent overview", () => {
  it("only includes real agent states in its summary, separate from the workspace task count", () => {
    expect(teamSummary([root, agent("Dot")])).toBe("1 agent");
    expect(teamSummary([root, agent("A", { status: "needs_you" }), agent("B", { status: "working" }),
      agent("C", { status: "offline" })])).toBe("3 agents · 1 working · 1 agent needs you · 1 offline");
  });

  it("distinguishes cloud accounts from dedicated computers", () => {
    expect(agentLocation(agent("Dot"))).toBe("Cloud");
    expect(agentLocation(agent("Bot", { adapter_type: "boat_managed" }))).toBe("Cloud VM");
    expect(agentLocation(agent("Hermes", { where: "your_machine" }))).toBe("Your Server");
  });

  it("only links to supported setup paths and keeps the server shortcut unambiguous", () => {
    const open = vi.fn();
    const create = vi.fn();
    render(<FirstAgent orchestrator={root} onOpen={open} onCreate={create} />);
    const shortcuts = within(screen.getByRole("list", { name: "Quick connections" }));
    for (const link of shortcuts.getAllByRole("link")) {
      const product = new URL(link.getAttribute("href")!, "https://example.test").searchParams.get("agent");
      expect(tileFor(product)).toBeTruthy();
    }
    expect(shortcuts.getByRole("link", { name: /Hermes on your server/ }).getAttribute("href")).toBe("/agents/new?agent=hermes");
    expect(shortcuts.getByRole("link", { name: "Connect Muse" })).toBeTruthy();
    expect(shortcuts.queryByText(/experimental/i)).toBeNull();
    expect(screen.getByRole("link", { name: "All connections" }).getAttribute("href")).toBe("/agents/new");
    fireEvent.click(screen.getByRole("button", { name: /Marley/ }));
    expect(open).toHaveBeenCalledWith(root.id);
    fireEvent.click(screen.getByRole("button", { name: "Create an agent" }));
    expect(create).toHaveBeenCalledOnce();
  });

  it("omits managed creation when unavailable", () => {
    render(<FirstAgent onOpen={vi.fn()} />);
    expect(screen.queryByRole("button", { name: /Create/ })).toBeNull();
    expect(screen.getByRole("link", { name: "All connections" })).toBeTruthy();
  });

  it("opens the right detail once from the list's named button", () => {
    const open = vi.fn();
    render(<AgentList agents={[root, agent("Scout", { reports_to: root.id, title: "Research" })]} selectedId={null} onOpen={open} />);
    fireEvent.click(screen.getByRole("button", { name: /Scout/ }));
    expect(open).toHaveBeenCalledExactlyOnceWith("Scout");
    expect(screen.getByText("Reports to Marley")).toBeTruthy();
  });

  it("reserves the raised casing for larger emblems and keeps the same accessible mark", () => {
    const { rerender } = render(<AgentLogo product="grok_bot" size={44} />);
    expect(screen.getByRole("img", { name: "Grok Bot" }).dataset.emblem).toBe("grok_bot");
    rerender(<AgentLogo product="grok_bot" size={26} />);
    expect(screen.getByRole("img", { name: "Grok Bot" }).dataset.emblem).toBeUndefined();
  });
});
