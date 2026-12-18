import { describe, expect, it } from "vitest";

import {
  CODE_LIFETIME_MS,
  apiOrigin,
  bridgeState,
  codeDeadline,
  enrollCommands,
  enrollView,
  formatCountdown,
  lastSeenWords,
  secondsLeft,
} from "./logic";
import type { BridgeLink } from "./types";

const link = (over: Partial<BridgeLink> = {}): BridgeLink => ({
  id: "b1",
  public_id: "lnk_b1",
  label: "My computer",
  status: "pending",
  enrolled_at: null,
  last_seen_at: null,
  online: false,
  harnesses: [],
  ...over,
});
const claude = { kind: "claude" as const, version: "2.1.0", agent_id: "a1" };

describe("api origin and commands", () => {
  it("drops the /api suffix and trailing slashes", () => {
    expect(apiOrigin("http://localhost:8150/api")).toBe("http://localhost:8150");
    expect(apiOrigin("http://localhost:8150/api/")).toBe("http://localhost:8150");
    expect(apiOrigin("https://demarly.example.com/API")).toBe("https://demarly.example.com");
    expect(apiOrigin("https://demarly.example.com")).toBe("https://demarly.example.com");
    expect(apiOrigin("https://x.example/apis/api")).toBe("https://x.example/apis");
  });
  it("resolves a relative base against the page origin", () => {
    expect(apiOrigin("/api", "http://localhost:3150")).toBe("http://localhost:3150");
  });
  it("builds the README commands with the origin and code", () => {
    const cmds = enrollCommands("http://localhost:8150", "dbe_abc").map((c) => c.command);
    expect(cmds).toEqual([
      "cd bridge",
      "npm.cmd install",
      "npm.cmd start -- enroll --api http://localhost:8150 --code dbe_abc",
      "npm.cmd start -- start",
    ]);
  });
});

describe("code expiry", () => {
  const received = Date.parse("2026-12-02T10:00:00Z");
  it("uses the server deadline when the clocks agree", () => {
    expect(codeDeadline("2026-12-02T10:09:58Z", received)).toBe(Date.parse("2026-12-02T10:09:58Z"));
  });
  it("never runs longer than the code's lifetime when the browser clock is behind", () => {
    expect(codeDeadline("2026-12-02T10:25:00Z", received)).toBe(received + CODE_LIFETIME_MS);
  });
  it("falls back to the lifetime on a bad timestamp", () => {
    expect(codeDeadline("nope", received)).toBe(received + CODE_LIFETIME_MS);
  });
  it("counts down in whole seconds and stops at zero", () => {
    expect(secondsLeft(received + 600_000, received)).toBe(600);
    expect(secondsLeft(received + 1_500, received)).toBe(2);
    expect(secondsLeft(received, received + 5_000)).toBe(0);
    expect(formatCountdown(600)).toBe("10:00");
    expect(formatCountdown(597)).toBe("9:57");
    expect(formatCountdown(5)).toBe("0:05");
    expect(formatCountdown(-3)).toBe("0:00");
  });
});

describe("connection state", () => {
  it("maps link fields to one state", () => {
    expect(bridgeState(link())).toBe("not_enrolled");
    expect(bridgeState(link({ enrolled_at: "t", status: "active", online: true }))).toBe("connected");
    expect(bridgeState(link({ enrolled_at: "t", status: "active", online: false }))).toBe("offline");
    expect(bridgeState(link({ enrolled_at: "t", status: "disabled", online: false }))).toBe("disabled");
    expect(bridgeState(link({ enrolled_at: "t", status: "revoked", online: true }))).toBe("revoked");
  });
  it("words last seen honestly", () => {
    const rel = () => "2 min ago";
    expect(lastSeenWords(link(), rel)).toBe("Waiting for the bridge to enroll");
    expect(lastSeenWords(link({ enrolled_at: "t" }), rel)).toBe("Enrolled, never connected");
    expect(lastSeenWords(link({ enrolled_at: "t", last_seen_at: "t" }), rel)).toBe("Last seen 2 min ago");
    expect(lastSeenWords(link({ enrolled_at: "t", last_seen_at: "t", online: true }), rel)).toBe("Heard from 2 min ago");
  });
});

describe("enrollment view", () => {
  const deadline = 1_000_000;
  it("waits for the code, then expires it at the deadline", () => {
    expect(enrollView(link(), deadline, deadline - 1)).toBe("waiting_code");
    expect(enrollView(link(), deadline, deadline)).toBe("expired");
  });
  it("ignores the deadline once enrolled", () => {
    expect(enrollView(link({ enrolled_at: "t", status: "active" }), deadline, deadline + 1)).toBe("waiting_start");
  });
  it("tells connected-with-agents from connected-with-none", () => {
    expect(enrollView(link({ enrolled_at: "t", status: "active", online: true }), deadline, 0)).toBe("no_harness");
    expect(enrollView(link({ enrolled_at: "t", status: "active", online: true, harnesses: [claude] }), deadline, 0)).toBe("connected");
  });
  it("treats a revoked, disabled or vanished link as revoked", () => {
    expect(enrollView(null, deadline, 0)).toBe("revoked");
    expect(enrollView(link({ status: "revoked" }), deadline, 0)).toBe("revoked");
    expect(enrollView(link({ status: "disabled", enrolled_at: "t" }), deadline, 0)).toBe("revoked");
  });
});
