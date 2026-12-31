import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { connectorsApi } from "./api";
import { ApprovalCard } from "./approval-card";
import { sampleConnectorsData } from "./demo-data";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it("warns about an unconfirmed decision until the server supplies an outcome", async () => {
  const approval = sampleConnectorsData().approvals[0];
  const approve = vi.spyOn(connectorsApi, "approve").mockRejectedValue(new Error("Response lost."));
  const { rerender } = render(<ApprovalCard approval={approval} />);
  fireEvent.click(screen.getByRole("button", { name: "Approve" }));
  const warning = await screen.findByRole("alert");
  expect(warning.textContent).toContain("Check the connected app");
  expect(warning.textContent).not.toContain("Nothing was changed");
  rerender(<ApprovalCard approval={{ ...approval, status: "executed" }} />);
  expect(screen.queryByRole("alert")).toBeNull();
  expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
  expect(approve).toHaveBeenCalledTimes(1);
});
