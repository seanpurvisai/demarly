import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { SWRConfig } from "swr";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { API_BASE_URL } from "@/lib/api";
import { fetcher } from "@/lib/swr";

import { computerApi, liveViewUrl, type ComputerStatus } from "./api";
import { ComputerPanel } from "./computer-panel";
import { computerPill, computerStateMessage, readFrameReport, statusRefresh } from "./model";

const AGENT = "4b0f6a4e-0000-4000-8000-000000000001";

function status(over: Partial<ComputerStatus> = {}): ComputerStatus {
  return {
    agent_id: AGENT,
    provider: "fake",
    state: "running",
    vm_state: "ready",
    screen_available: true,
    screen_width: 1280,
    screen_height: 800,
    control: { holder: "none", lease_id: null, expires_at: null },
    agent_working: false,
    can_take_control: true,
    error_code: null,
    message: "Live.",
    last_screenshot_at: null,
    ...over,
  };
}

const json = (body: unknown, code = 200) => new Response(JSON.stringify(body), { status: code, headers: { "content-type": "application/json" } });

describe("computer model", () => {
  it("names each state with a word and a status", () => {
    expect(computerPill(status())).toEqual({ status: "ready", label: "Live" });
    expect(computerPill(status({ agent_working: true })).label).toBe("Live, agent working");
    expect(computerPill(status({ control: { holder: "you", lease_id: "l", expires_at: "x" } })).label).toBe("You are in control");
    expect(computerPill(status({ state: "stopped" })).label).toBe("Stopped");
    expect(computerPill(status({ state: "unavailable" })).label).toBe("Not available");
  });

  it("explains a screen that failed for lack of screen tools", () => {
    const failed = status({ state: "error", error_code: "desktop_tools_missing", message: "The screen could not start." });
    expect(computerStateMessage(failed)).toMatch(/lacks the screen tools/);
    expect(computerStateMessage(status({ state: "error", error_code: "screen_tools_digest_mismatch" }))).toMatch(/Reconnect/);
    expect(computerStateMessage(status({ state: "error", error_code: "other", message: "API words." }))).toBe("API words.");
    expect(computerStateMessage(status({ error_code: "desktop_tools_missing", message: "Live." }))).toBe("Live.");
  });

  it("asks again quickly only while starting", () => {
    expect(statusRefresh(status({ state: "booting" }))).toBe(2000);
    expect(statusRefresh(status())).toBe(10_000);
    expect(statusRefresh(undefined)).toBe(0);
  });

  it("reads only known frame reports", () => {
    expect(readFrameReport({ demarlyScreen: "connected" })).toBe("connected");
    expect(readFrameReport({ demarlyScreen: "<script>" })).toBeNull();
    expect(readFrameReport("connected")).toBeNull();
  });

  it("frames only screen paths under the API", () => {
    expect(liveViewUrl({ path: "/computer-screen/abc_DEF-1==/" })).toBe(`${API_BASE_URL}/computer-screen/abc_DEF-1==/`);
    expect(() => liveViewUrl({ path: "https://evil.example/" })).toThrow();
    expect(() => liveViewUrl({ path: "/computer-screen/x/../../agents/" })).toThrow();
  });
});

describe("computer API", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("posts take control, live view and hand back to the agent's routes", async () => {
    const f = vi.fn(async () => json(status()));
    vi.stubGlobal("fetch", f);
    await computerApi.takeControl(AGENT);
    await computerApi.live(AGENT, "control");
    await computerApi.handBack(AGENT);
    await computerApi.start(AGENT, true);
    const calls = f.mock.calls.map((c) => {
      const [url, init] = c as unknown as [string, RequestInit];
      return [init.method, url.replace(API_BASE_URL, ""), init.body ?? null];
    });
    expect(calls).toEqual([
      ["POST", `/managed-agents/${AGENT}/computer/control`, null],
      ["POST", `/managed-agents/${AGENT}/computer/live`, JSON.stringify({ policy: "control" })],
      ["DELETE", `/managed-agents/${AGENT}/computer/control`, null],
      ["POST", `/managed-agents/${AGENT}/computer/start`, JSON.stringify({ reconnect: true })],
    ]);
  });
});

describe("ComputerPanel", () => {
  beforeEach(() => {
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:frame"), revokeObjectURL: vi.fn() }));
  });
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  function mount(responses: (url: string, init?: RequestInit) => Response) {
    const f = vi.fn(async (url: string, init?: RequestInit) => responses(url, init));
    vi.stubGlobal("fetch", f);
    render(
      <SWRConfig value={{ fetcher, provider: () => new Map(), dedupingInterval: 0 }}>
        <ComputerPanel agentId={AGENT} agentName="Research" />
      </SWRConfig>,
    );
    return f;
  }

  it("shows a stopped screen with Start screen", async () => {
    const f = mount((url) => (url.endsWith("/start") ? json(status({ state: "booting", message: "Starting the screen." })) : json(status({ state: "stopped", message: "Its computer is stopped." }))));
    fireEvent.click(await screen.findByRole("button", { name: "Start screen" }));
    await waitFor(() => expect(f.mock.calls.some((c) => String(c[0]).endsWith("/computer/start"))).toBe(true));
    expect(await screen.findByText("Starting")).toBeTruthy();
  });

  it("says why the screen failed when the VM lacks the screen tools", async () => {
    mount(() => json(status({ state: "error", screen_available: false, error_code: "desktop_tools_missing", message: "The screen could not start." })));
    const reasons = await screen.findAllByText(/This computer lacks the screen tools/);
    expect(reasons.length).toBeGreaterThan(0);
    expect(screen.queryByText("The screen could not start.")).toBeNull();
    expect(screen.getByRole("button", { name: "Reconnect" })).toBeTruthy();
    expect(screen.getByText("Not responding")).toBeTruthy();
  });

  it("shows the live thumbnail and opens the sandboxed live view", async () => {
    mount((url) => {
      if (url.endsWith("/screenshot")) return new Response("<svg/>", { status: 200, headers: { "content-type": "image/svg+xml" } });
      if (url.endsWith("/live")) return json({ path: "/computer-screen/tok/", policy: "view", expires_at: "2026-12-03T00:00:00Z" });
      return json(status());
    });
    const open = await screen.findByRole("button", { name: "Open the live screen of Research" });
    await waitFor(() => expect(open.querySelector("img")?.getAttribute("src")).toBe("blob:frame"));
    fireEvent.click(open);
    const frame = (await screen.findByTitle("Live screen of Research")) as HTMLIFrameElement;
    expect(frame.getAttribute("sandbox")).toBe("allow-scripts");
    expect(frame.getAttribute("src")).toBe(`${API_BASE_URL}/computer-screen/tok/`);
    expect(screen.getByRole("button", { name: "Take control" })).toBeTruthy();
  });

  it("replaces the live frame when taking control and handing it back", async () => {
    let current = status();
    const policies: string[] = [];
    mount((url, init) => {
      if (url.endsWith("/screenshot")) return new Response("<svg/>");
      if (url.endsWith("/control")) {
        current = init?.method === "POST"
          ? status({ control: { holder: "you", lease_id: "test-lease", expires_at: "2026-12-05T00:00:00Z" } })
          : status();
      }
      if (url.endsWith("/live")) {
        const { policy } = JSON.parse(String(init?.body));
        policies.push(policy);
        return json({ path: `/computer-screen/${policy}-${policies.length}/`, policy });
      }
      return json(current);
    });
    async function frameWith(path: string) {
      return waitFor(() => {
        const frame = screen.getByTitle("Live screen of Research");
        expect(frame.getAttribute("src")).toBe(`${API_BASE_URL}/computer-screen/${path}/`);
        expect(frame.getAttribute("sandbox")).toBe("allow-scripts");
        return frame;
      });
    }

    fireEvent.click(await screen.findByRole("button", { name: "Open the live screen of Research" }));
    const viewer = await frameWith("view-1");
    fireEvent.click(screen.getByRole("button", { name: "Take control" }));
    const controller = await frameWith("control-2");
    expect(controller).not.toBe(viewer);

    fireEvent.click(screen.getByRole("button", { name: "Hand back" }));
    expect(await frameWith("view-3")).not.toBe(controller);
    expect(policies).toEqual(["view", "control", "view"]);
  });

  it("does not offer take control while the agent works", async () => {
    mount((url) => {
      if (url.endsWith("/screenshot")) return new Response("<svg/>", { status: 200 });
      if (url.endsWith("/live")) return json({ path: "/computer-screen/tok/", policy: "view", expires_at: "2026-12-03T00:00:00Z" });
      return json(status({ agent_working: true, can_take_control: false }));
    });
    fireEvent.click(await screen.findByRole("button", { name: "Open the live screen of Research" }));
    const take = await screen.findByRole("button", { name: "Take control" });
    expect(take.hasAttribute("disabled") || take.getAttribute("aria-disabled") === "true").toBe(true);
  });
});
