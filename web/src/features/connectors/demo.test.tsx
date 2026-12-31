import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { ToastProvider } from "@/components/ui/toast";

import { ConnectedTab } from "./connected-tab";
import { ConnectorsDemo } from "./demo";
import { sampleConnectorsData, type ConnectorsDemoData } from "./demo-data";
import type { Connection } from "./types";

const search = vi.hoisted(() => ({ value: "" }));
vi.mock("next/navigation", () => ({ useSearchParams: () => new URLSearchParams(search.value) }));

const fetchSpy = vi.fn(() => Promise.reject(new Error("the demo reached the network")));
const streamSpy = vi.fn();

beforeEach(() => {
  vi.stubGlobal("fetch", fetchSpy);
  vi.stubGlobal("EventSource", class { constructor(url: string) { streamSpy(url); } close() {} addEventListener() {} });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
  search.value = "";
});

const demo = (data?: ConnectorsDemoData) => render(<ToastProvider><ConnectorsDemo data={data} /></ToastProvider>);
const expectBlocked = async (count: number) => waitFor(() => expect(screen.getAllByText("Nothing was changed")).toHaveLength(count));

it("shows connected apps with bundled marks, and loads nothing from outside", async () => {
  const { container } = demo();
  const connected = await screen.findByRole("region", { name: "Connected" });
  expect(within(connected).getAllByRole("listitem")).toHaveLength(14);
  const gmail = within(connected).getByRole("heading", { name: "Gmail" }).closest("li")!;
  expect(gmail.querySelector("svg path")).not.toBeNull();
  expect(gmail.textContent).toContain("Custom, 3 tools");
  for (const name of ["Slack", "LinkedIn"]) {
    const app = within(connected).getByRole("heading", { name }).closest("li")!;
    expect(app.querySelector("svg[viewBox='0 0 24 24'] path[d^='M']")).not.toBeNull();
  }
  expect(container.querySelector("img")).toBeNull();
  expect(container.textContent).not.toMatch(/\b(demo|sample)\b/i);
  expect(fetchSpy).not.toHaveBeenCalled();
  expect(streamSpy).not.toHaveBeenCalled();
});

it("never confirms a sign-in or sends a write", async () => {
  search.value = "connection=someone-elses";
  demo();
  fireEvent.click((await screen.findAllByRole("button", { name: "Connect Calendly" }))[0]);
  await expectBlocked(1);

  fireEvent.click(within(screen.getByRole("region", { name: "Connected" })).getAllByRole("button", { name: "Manage tools" })[0]);
  fireEvent.click(await screen.findByRole("button", { name: "Save access" }));
  await expectBlocked(2);
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));

  fireEvent.click(screen.getByRole("tab", { name: /Approvals/ }));
  fireEvent.click(await screen.findByRole("button", { name: "Approve" }));
  await expectBlocked(3);
  expect(fetchSpy).not.toHaveBeenCalled();
  expect(streamSpy).not.toHaveBeenCalled();
});

it("shows access for each sample agent", async () => {
  search.value = "tab=access";
  demo();
  const cell = await screen.findByRole("button", { name: /^Muse, HubSpot: No access/ });
  fireEvent.click(cell);
  fireEvent.click(await screen.findByRole("radio", { name: /Read tools only/ }));
  fireEvent.click(screen.getByRole("button", { name: "Save access" }));
  await expectBlocked(1);
  expect(fetchSpy).not.toHaveBeenCalled();
});

it("drops account names and logo addresses that slip into demo data", async () => {
  const data = sampleConnectorsData();
  data.connections = data.connections.map((c) => ({ ...c, account_label: "Private account", logo_url: "https://logos.example.com/x" }));
  const { container } = demo(data);
  await screen.findByRole("region", { name: "Connected" });
  expect(container.innerHTML).not.toContain("Private account");
  expect(container.innerHTML).not.toContain("example.com");
});

it("still names the account on a signed-in page", () => {
  const connection: Connection = {
    id: "drive", toolkit: "googledrive", name: "Google Drive", logo_url: null, status: "connected", account_label: "Private account",
    tool_mode: "read", tools: null, connected_at: null, last_used_at: null, created_at: "2026-12-01T00:00:00Z",
  };
  render(<ToastProvider><ConnectedTab connections={[connection]} onManage={vi.fn()} onReconnect={vi.fn()} busy={false} /></ToastProvider>);
  expect(screen.getByText("Private account")).toBeTruthy();
  expect(screen.getByText("GD")).toBeTruthy();
});

it("keeps an approved write with no result visible without offering another decision", async () => {
  const data = sampleConnectorsData();
  data.approvals = [{ ...data.approvals[0], status: "approved", decided_at: new Date().toISOString() }];
  search.value = "tab=approvals";
  demo(data);
  const section = await screen.findByRole("region", { name: "Unconfirmed writes" });
  expect(section.textContent).toContain("Check the connected app");
  expect(await screen.findByRole("button", { name: "Waiting (1)" })).toBeTruthy();
  expect(screen.queryByText("Nothing is waiting for you")).toBeNull();
  expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Reject" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "All" }));
  expect(await screen.findByText("Waiting for the app to confirm the result")).toBeTruthy();
  expect(fetchSpy).not.toHaveBeenCalled();
});

it("avoids promising that a failed write had no effect", async () => {
  const data = sampleConnectorsData();
  data.approvals = [{ ...data.approvals[0], status: "failed", error: "Response lost." }];
  search.value = "tab=approvals";
  demo(data);
  fireEvent.click(await screen.findByRole("button", { name: "All" }));
  expect(await screen.findByText(/Response lost.*Check the connected app/)).toBeTruthy();
  expect(screen.queryByText("It did not run.")).toBeNull();
  expect(fetchSpy).not.toHaveBeenCalled();
});
