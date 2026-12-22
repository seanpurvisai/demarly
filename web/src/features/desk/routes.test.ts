import { expect, it } from "vitest";

import { needsYouHref } from "./routes";

it("keeps a new draft or the open thread when opening Needs you", () => {
  expect(needsYouHref(null, true)).toBe("/desk?new=1&needs=1");
  expect(needsYouHref("one", false)).toBe("/desk?thread=one&needs=1");
  expect(needsYouHref("one&new=1", true)).toBe("/desk?thread=one%26new%3D1&needs=1");
  expect(needsYouHref(null)).toBe("/desk?needs=1");
});
