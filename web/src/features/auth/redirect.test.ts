import { describe, expect, it } from "vitest";

import { loginDestination } from "./redirect";

describe("loginDestination", () => {
  it("preserves a deep link and its query after sign-in", () => {
    expect(loginDestination("/oauth/authorize?request=oar_example#details")).toBe(
      "/oauth/authorize?request=oar_example#details",
    );
  });

  it.each([undefined, "https://example.test", "//example.test", "/\\[", "/\\example.test", "/.//example.test", "/login/"])(
    "uses Desk for an invalid destination %s",
    (next) => expect(loginDestination(next)).toBe("/desk"),
  );
});
