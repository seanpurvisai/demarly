import assert from "node:assert/strict";
import test from "node:test";
import config from "../web/next.config.ts";

test("cockpit routes deny framing and plugins, constrain base URLs and enforce HTTPS on secure hosts", async () => {
  const rule = (await config.headers()).find(({ source }) => source === "/:path*");
  const headers = Object.fromEntries(rule.headers.map(({ key, value }) => [key, value]));
  assert.equal(headers["X-Frame-Options"], "DENY");
  assert.equal(headers["X-Content-Type-Options"], "nosniff");
  assert.equal(headers["Strict-Transport-Security"], "max-age=31536000");
  for (const directive of ["frame-ancestors 'none'", "base-uri 'self'", "object-src 'none'"]) {
    assert.ok(headers["Content-Security-Policy"].includes(directive));
  }
});
