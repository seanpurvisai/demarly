import { fireEvent, render } from "@testing-library/react";
import { expect, it } from "vitest";

import { ConnectorLogo } from "./common";

it("reserves the logo tile and replaces a failed lazy image with its monogram", () => {
  const { container, rerender } = render(<ConnectorLogo name="Google Drive" logoUrl="https://logos.composio.dev/api/bad-slug" />);
  const tile = container.firstElementChild;
  const img = container.querySelector("img")!;
  expect(img.loading || img.getAttribute("loading")).toBe("lazy");
  fireEvent.error(img);
  expect(container.firstElementChild).toBe(tile);
  expect(container.textContent).toBe("GD");
  expect(container.querySelector("img")).toBeNull();
  rerender(<ConnectorLogo name="Google Drive" logoUrl="https://logos.composio.dev/api/googledrive" />);
  expect(container.querySelector("img")?.src).toContain("googledrive");
  rerender(<ConnectorLogo name="Mail (built-in)" logoUrl={null} />);
  expect(container.textContent).toBe("M");
});
