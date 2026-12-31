import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { SWRConfig } from "swr";
import { afterEach, expect, it, vi } from "vitest";

import { paths } from "./api";
import { ApprovalsTab } from "./approvals-tab";
import { sampleConnectorsData } from "./demo-data";
import { useConnections, useConnectorEvents } from "./hooks";

class TenantStream extends EventTarget {
  static current: TenantStream;
  constructor() {
    super();
    TenantStream.current = this;
  }
  close() {}
}

function Page() {
  useConnectorEvents();
  useConnections();
  return <ApprovalsTab onConnect={() => undefined} />;
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("refreshes approvals and connections when events may have been missed", async () => {
  vi.stubGlobal("EventSource", TenantStream);
  let row = sampleConnectorsData().approvals[0];
  const connections = vi.fn(() => []);
  const fetcher = async (path: string) => {
    if (path === paths.connections) return connections();
    const status = new URL(path, window.location.origin).searchParams.get("status");
    return !status || status === row.status ? [row] : [];
  };
  render(<SWRConfig value={{ fetcher }}><Page /></SWRConfig>);
  expect(await screen.findByRole("button", { name: "Approve" })).toBeTruthy();
  expect(connections).toHaveBeenCalledTimes(1);

  // A restart after claiming the write can lose the approval event.
  row = { ...row, status: "approved" };
  TenantStream.current.dispatchEvent(new MessageEvent("ready"));
  expect(await screen.findByRole("region", { name: "Unconfirmed writes" })).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
  expect(connections).toHaveBeenCalledTimes(2);

  row = { ...row, status: "executed" };
  TenantStream.current.dispatchEvent(new MessageEvent("resync"));
  await waitFor(() => expect(screen.queryByRole("region", { name: "Unconfirmed writes" })).toBeNull());
  expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
  expect(connections).toHaveBeenCalledTimes(3);
});
