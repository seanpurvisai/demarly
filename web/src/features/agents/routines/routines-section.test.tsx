import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { SWRConfig } from "swr";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ToastProvider } from "@/components/ui/toast";
import { API_BASE_URL } from "@/lib/api";
import { fetcher } from "@/lib/swr";

import { RoutinesSection } from "./routines-section";
import type { Routine } from "./types";

const future = new Date(Date.now() + 3 * 3600_000).toISOString();

const base: Routine = {
  id: "r1",
  agent_id: "a1",
  agent_name: "Scout",
  name: "Morning brief",
  instructions: "Summarise what changed.",
  schedule: { kind: "weekdays", time: "09:00" },
  timezone: "America/New_York",
  enabled: true,
  next_run_at: future,
  last_run_at: new Date(Date.now() - 3600_000).toISOString(),
  last_status: "done",
  last_run: { id: "u1", status: "done", summary: "Three things changed.", error: null, handoff_id: "h1", finished_at: null },
  created_at: "",
  updated_at: "",
};

type Call = { method: string; path: string; body: unknown };

function mount(routines: Routine[]) {
  const calls: Call[] = [];
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    const path = url.replace(API_BASE_URL, "");
    const method = init?.method ?? "GET";
    calls.push({ method, path, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const json = (body: unknown, status = 200) =>
      new Response(status === 204 ? null : JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
    if (method === "GET") return json(routines);
    if (method === "DELETE") return json(null, 204);
    return json({ ...routines[0], enabled: path.endsWith("/enable") });
  });
  vi.stubGlobal("fetch", fetchMock);
  render(
    <SWRConfig value={{ fetcher, provider: () => new Map(), dedupingInterval: 0 }}>
      <ToastProvider>
        <RoutinesSection agentId="a1" />
      </ToastProvider>
    </SWRConfig>,
  );
  return calls;
}

class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}

describe("RoutinesSection", () => {
  beforeEach(() => {
    vi.stubGlobal("ResizeObserver", ResizeObserverStub); // jsdom lacks it; the segmented control measures with it
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("lists a routine with its schedule in words, next run and last result", async () => {
    mount([base]);
    expect(await screen.findByText("Morning brief")).toBeTruthy();
    expect(screen.getByText("Weekdays at 9:00 am · America/New_York")).toBeTruthy();
    expect(screen.getByText("in 3 h")).toBeTruthy();
    expect(screen.getByText("Done")).toBeTruthy(); // status as a word
    expect(screen.getByText("Three things changed.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "View last handoff" }).getAttribute("href")).toBe("/handoffs/h1");
  });

  it("says so when there are no routines", async () => {
    mount([]);
    expect(await screen.findByText(/No routines yet/)).toBeTruthy();
    expect(screen.getByRole("button", { name: /Add a routine/ })).toBeTruthy();
  });

  it("pauses an enabled routine", async () => {
    const calls = mount([base]);
    fireEvent.click(await screen.findByRole("switch", { name: "Morning brief: enabled" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/routines/r1/pause")).toBe(true));
  });

  it("shows a paused routine as not scheduled and enables it", async () => {
    const calls = mount([{ ...base, enabled: false, next_run_at: null }]);
    expect(await screen.findByText("Not scheduled")).toBeTruthy();
    fireEvent.click(screen.getByRole("switch", { name: "Morning brief: paused" }));
    await waitFor(() => expect(calls.some((c) => c.path === "/routines/r1/enable")).toBe(true));
  });

  it("runs now, and disables the button while a run is open", async () => {
    const calls = mount([base]);
    fireEvent.click(await screen.findByRole("button", { name: "Run Morning brief now" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/routines/r1/run")).toBe(true));
    cleanup();
    mount([{ ...base, last_status: "running", last_run: { ...base.last_run!, status: "running" } }]);
    const button = (await screen.findByRole("button", { name: "Run Morning brief now" })) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    expect(screen.getAllByText("Running").length).toBeGreaterThan(0); // the status word, as well as the button
  });

  it("asks before deleting, then deletes", async () => {
    const calls = mount([base]);
    fireEvent.click(await screen.findByRole("button", { name: "Delete Morning brief" }));
    expect(await screen.findByText("Delete this routine?")).toBeTruthy();
    expect(calls.some((c) => c.method === "DELETE")).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Delete routine" }));
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE" && c.path === "/routines/r1")).toBe(true));
  });

  it("creates a routine from the form with a preset schedule", async () => {
    const calls = mount([]);
    fireEvent.click(await screen.findByRole("button", { name: /Add a routine/ }));
    fireEvent.click(screen.getByRole("button", { name: "Add routine" })); // empty: nothing is sent
    expect(await screen.findByText("Give this routine a name.")).toBeTruthy();
    expect(calls.some((c) => c.method === "POST")).toBe(false);

    fireEvent.change(screen.getByLabelText(/^Name/), { target: { value: "Weekly digest" } });
    fireEvent.change(screen.getByLabelText(/^Instructions/), { target: { value: "Write the digest." } });
    fireEvent.click(screen.getByRole("radio", { name: "Weekly" }));
    fireEvent.click(screen.getByRole("button", { name: "Add routine" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    const post = calls.find((c) => c.method === "POST")!;
    expect(post.path).toBe("/agents/a1/routines");
    expect(post.body).toMatchObject({
      name: "Weekly digest",
      instructions: "Write the digest.",
      schedule: { kind: "weekly", time: "09:00", days: [1] },
    });
  });
});
