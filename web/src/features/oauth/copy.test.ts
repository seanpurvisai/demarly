import { describe, expect, it } from "vitest";

import { authorizeErrorMessage, explainScope, explainScopes, kindLabel, requestErrorMessage, safeRedirect } from "./copy";

const ALL = ["kb:read", "kb:write", "connectors:read", "connectors:write", "handoffs:work", "handoffs:delegate"];

describe("explainScopes", () => {
  it("explains every Demarly scope in plain language", () => {
    for (const scope of ALL) {
      const e = explainScope(scope);
      expect(e.scope).toBe(scope);
      expect(e.title).not.toMatch(/:/); // no raw scope names in the headline
      expect(e.title[0]).toBe(e.title[0].toUpperCase()); // sentence case
      expect(e.title.split(" ").slice(1).every((w) => w === w.toLowerCase())).toBe(true);
      expect(e.detail.length).toBeGreaterThan(20);
    }
  });

  it("orders reading before writing and drops duplicates", () => {
    const out = explainScopes(["handoffs:work", "kb:write", "kb:read", "kb:read", "connectors:write"]);
    expect(out.map((e) => e.scope)).toEqual(["kb:read", "kb:write", "connectors:write", "handoffs:work"]);
  });

  it("marks what can change things", () => {
    expect(explainScope("kb:read").writes).toBe(false);
    expect(explainScope("connectors:write").writes).toBe(true);
    expect(explainScope("connectors:write").detail).toMatch(/approval/);
  });

  it("is honest about unknown scopes", () => {
    const e = explainScope("offline_access");
    expect(e.title).toBe("An unrecognised permission");
    expect(e.detail).toContain("offline_access");
    expect(explainScopes(["zzz", "kb:read"]).map((x) => x.scope)).toEqual(["kb:read", "zzz"]);
  });
});

describe("messages", () => {
  it("names link kinds", () => {
    expect(kindLabel("claude")).toBe("Claude account");
    expect(kindLabel("nope")).toBe("Connection");
  });

  it("maps authorize errors calmly", () => {
    expect(authorizeErrorMessage("invalid_redirect_uri").title).toMatch(/did not register/);
    expect(authorizeErrorMessage("anything").title).toBe("The sign-in request was incomplete");
  });

  it("maps request errors", () => {
    expect(requestErrorMessage(404, "request_not_found", "x").title).toBe("This request does not exist");
    expect(requestErrorMessage(410, "request_expired", "x").title).toMatch(/expired/);
    expect(requestErrorMessage(410, "link_inactive", "x").title).toMatch(/no longer active/);
    expect(requestErrorMessage(500, "internal_error", "Boom.").detail).toBe("Boom.");
  });
});

describe("safeRedirect", () => {
  it("allows https, loopback http and native app schemes", () => {
    expect(safeRedirect("https://claude.ai/api/mcp/auth_callback?code=a&state=b")).not.toBeNull();
    expect(safeRedirect("http://127.0.0.1:6274/cb?code=a")).not.toBeNull();
    expect(safeRedirect("http://localhost:3000/cb")).not.toBeNull();
    expect(safeRedirect("cursor://anysphere/cb?code=a")).not.toBeNull();
  });

  it("refuses script, data and non-loopback http", () => {
    expect(safeRedirect("javascript:alert(1)")).toBeNull();
    expect(safeRedirect("data:text/html,hi")).toBeNull();
    expect(safeRedirect("http://evil.example/cb")).toBeNull();
    expect(safeRedirect("/relative")).toBeNull();
    expect(safeRedirect(42)).toBeNull();
  });
});
