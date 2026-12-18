import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { ConsentScreen } from "./consent";

const useApi = vi.hoisted(() => vi.fn());
vi.mock("@/lib/swr", () => ({ useApi }));

afterEach(cleanup);

it.each([
  { requested: ["handoffs:work"], read: false, work: true },
  { requested: [], read: false, work: false },
  { requested: undefined, read: true, work: true },
])("preselects only requested scopes when supplied ($requested)", ({ requested, read, work }) => {
  useApi.mockReturnValue({
    data: {
      id: "oar_test",
      client: { name: "Example" },
      link: { id: "link_test", label: "Test link", kind: "claude", agents: [] },
      redirect_host: "example.test",
      scopes: ["kb:read", "handoffs:work"],
      requested_scopes: requested,
    },
  });
  render(<ConsentScreen requestId="oar_test" error={null} />);
  const boxes = screen.getAllByRole("checkbox");
  expect(boxes.map((box) => box.getAttribute("aria-checked"))).toEqual([String(read), String(work)]);
});
