import { describe, expect, it } from "vitest";

import type { ConnectAttempt } from "../types";
import {
  DELIVERY_LABEL,
  GROK_PROMPT_MAX,
  TILES,
  deliveryLabel,
  forgetAttempt,
  grokConnectorPrompt,
  grokPromptLink,
  minutesLeft,
  newerAttempt,
  panelView,
  parseProgress,
  progressItems,
  stageAction,
  tileFor,
  vpsMessage,
  type Tile,
} from "./connect-model";

const T0 = "2026-12-02T10:00:00.000Z";
const at = (min: number) => new Date(Date.parse(T0) + min * 60_000).toISOString();

function attempt(over: Partial<ConnectAttempt> = {}): ConnectAttempt {
  return {
    id: "c1",
    link_id: "l1",
    link_public_id: "lnk_1",
    product: "openai_dot",
    auth_mode: "oauth",
    mcp_url: "https://demarly.test/mcp/l/lnk_1",
    setup_steps: "",
    setup_message: "Connect to my Demarly workspace. Call demarly_register.",
    phase: "waiting",
    phase_timestamps: { waiting: T0 },
    created_at: T0,
    updated_at: T0,
    expires_at: at(30),
    registered_at: null,
    agent_id: null,
    agent_public_id: null,
    reconnect_agent_id: null,
    delivery_mode: "unverified",
    delivery_verified_at: null,
    delivery_check_id: null,
    delivery_check_expires_at: null,
    error_code: null,
    ...over,
  };
}

const tile = (id: string) => tileFor(id) as Tile;
const registered = { registered_at: at(3), agent_id: "a1", agent_public_id: "agt_1" };

describe("tiles", () => {
  it("separates cloud, terminal and server clients, keeping the local bridge out of the picker", () => {
    const ids = (family: Tile["family"]) => TILES.filter((t) => t.family === family).map((t) => t.product);
    expect(ids("cloud")).toEqual(["openai_dot", "claude_duet", "grok_bot", "muse"]);
    expect(ids("terminal")).toEqual(["claude_code", "codex", "hermes_cli"]);
    expect(ids("vps")).toEqual(["hermes", "openclaw", "custom"]);
    expect(TILES.filter((t) => t.experimental).map((t) => t.product)).toEqual(["muse"]);
    expect(tile("custom").name).toBe("Other VPS agent");
    expect(tileFor("bridge")).toBeNull();
  });
});

describe("panel state machine", () => {
  it.each(["claude_code", "codex", "hermes_cli"] as const)("waits for real %s sign-in and registration", (product) => {
    const t = tile(product);
    const a = attempt({ product, terminal_commands: { add: "client mcp add demarly", login: "login", remove: "remove" } });
    const view = (over: Partial<ConnectAttempt>) => panelView({ tile: t, attempt: { ...a, ...over }, acted: { connector: true } });
    expect(view({})).toMatchObject({ stage: "connector", primary: "copy_command", waiting: true, registered: false });
    expect(view({ terminal_commands: null }).primary).toBe("copy_url");
    expect(view({ auth_mode: "token" }).primary).toBe("start_again");
    expect(view({ error_code: "consent_rejected" }).failure?.retry).toBe("retry_consent");
    expect(view({ phase: "authorized" })).toMatchObject({ stage: "message", primary: "copy_message", registered: false });
    expect(view({ phase: "connected", ...registered })).toMatchObject({ stage: "finish", primary: "view_agent" });
  });

  it("shows nothing actionable until the attempt exists", () => {
    expect(panelView({ tile: tile("openai_dot"), attempt: null, acted: {} })).toMatchObject({ stage: "connector", primary: null, failure: null });
    expect(panelView({ tile: tile("hermes"), attempt: null, acted: {} }).stage).toBe("message");
  });

  it("walks a cloud tile from connector URL to setup message to the agent card", () => {
    const dot = tile("openai_dot");
    let v = panelView({ tile: dot, attempt: attempt(), acted: {} });
    expect(v).toMatchObject({ stage: "connector", primary: "copy_url", waiting: false });
    v = panelView({ tile: dot, attempt: attempt(), acted: { connector: true } });
    expect(v).toMatchObject({ stage: "connector", primary: "copy_url", waiting: true });
    v = panelView({ tile: dot, attempt: attempt({ phase: "authorized" }), acted: { connector: true } });
    expect(v).toMatchObject({ stage: "message", primary: "copy_message", waiting: false });
    v = panelView({ tile: dot, attempt: attempt({ phase: "checking_tools" }), acted: { connector: true, message: true } });
    expect(v).toMatchObject({ stage: "message", waiting: true });
    v = panelView({ tile: dot, attempt: attempt({ phase: "connected", ...registered }), acted: {} });
    expect(v).toMatchObject({ stage: "finish", primary: "view_agent", registered: true });
  });

  it("uses one primary action per tile and stage", () => {
    const a = attempt();
    expect(stageAction(tile("claude_duet"), "connector", a)).toBe("copy_url");
    expect(stageAction(tile("grok_bot"), "connector", a)).toBe("open_grok");
    expect(stageAction(tile("muse"), "connector", a)).toBe("copy_connector_message");
    for (const id of ["hermes", "openclaw", "custom"]) expect(stageAction(tile(id), "message", a)).toBe("copy_vps_message");
    expect(stageAction(tile("grok_bot"), "message", a)).toBe("open_grok");
    expect(stageAction(tile("grok_bot"), "message", attempt({ setup_message: "x".repeat(1001) }))).toBe("copy_message");
  });

  it("keeps a VPS tile on its one message until the API registers the agent", () => {
    const vps = tile("hermes");
    expect(panelView({ tile: vps, attempt: attempt({ product: "hermes", auth_mode: "token" }), acted: {} })).toMatchObject({ stage: "message", primary: "copy_vps_message" });
    expect(panelView({ tile: vps, attempt: attempt({ product: "hermes", phase: "authorized" }), acted: { message: true } })).toMatchObject({ stage: "message", waiting: true });
  });

  it("never claims readiness without the API phase: copying does not advance the stage", () => {
    const v = panelView({ tile: tile("claude_duet"), attempt: attempt(), acted: { connector: true, message: true } });
    expect(v.stage).toBe("connector");
    expect(v.registered).toBe(false);
  });

  it("asks a registered Grok Bot for its webhook, then offers View agent once delivery is verified", () => {
    const grok = tile("grok_bot");
    const base = attempt({ product: "grok_bot", phase: "connected", ...registered });
    expect(panelView({ tile: grok, attempt: base, acted: {} }).primary).toBe("view_agent");
    const verified = { ...base, delivery_mode: "wakes_on_handoff" as const, delivery_verified_at: at(6) };
    expect(panelView({ tile: grok, attempt: verified, acted: {} }).primary).toBe("view_agent");
    expect(panelView({ tile: grok, attempt: { ...base, phase: "testing_wake" }, acted: {} })).toMatchObject({ stage: "finish", primary: "view_agent", waiting: true });
  });
});

describe("failures and retries", () => {
  it("expired code: start again at the first step", () => {
    const v = panelView({ tile: tile("openai_dot"), attempt: attempt({ phase: "expired", error_code: "attempt_expired" }), acted: { connector: true } });
    expect(v.failure).toMatchObject({ kind: "expired", stage: "connector", retry: "start_again" });
    expect(v.primary).toBe("start_again");
    const vps = panelView({ tile: tile("openclaw"), attempt: attempt({ product: "openclaw", phase: "expired" }), acted: {} });
    expect(vps.failure).toMatchObject({ kind: "expired", stage: "message" });
  });

  it("offers the same link when the waiting attempt reports consent_rejected", () => {
    const duet = tile("claude_duet");
    const rejected = attempt({ product: "claude_duet", error_code: "consent_rejected", updated_at: at(2) });
    const input = { tile: duet, attempt: rejected, acted: { connector: true } };
    const view = panelView(input);
    expect(view.failure).toMatchObject({ kind: "consent", stage: "connector", retry: "retry_consent" });
    expect(view.failure?.body).toContain("choose Connect again, then Allow");
    expect(view.failure?.body).toContain("You can use the same link.");

    expect(panelView({ ...input, consentDismissedAt: rejected.updated_at }).failure).toBeNull();
    expect(panelView({
      ...input,
      attempt: { ...rejected, updated_at: at(3) },
      consentDismissedAt: rejected.updated_at,
    }).failure?.kind).toBe("consent");
    expect(panelView({ ...input, attempt: { ...rejected, phase: "authorized", error_code: null } }).failure).toBeNull();
  });

  it("failed wake check: the card stays, and the retry is at the check step", () => {
    const failed = { phase: "failed" as const, error_code: "delivery_check_expired", ...registered };
    const dot = panelView({ tile: tile("openai_dot"), attempt: attempt(failed), acted: {} });
    expect(dot.failure).toMatchObject({ kind: "check", stage: "finish", retry: "reconnect" });
    expect(dot.registered).toBe(true);
    expect(dot.failure?.body).toContain("ran out of time");
    const grok = panelView({ tile: tile("grok_bot"), attempt: attempt({ ...failed, product: "grok_bot" }), acted: {} });
    expect(grok.failure).toMatchObject({ kind: "check", retry: "reconnect" });
  });

  it("expired VPS pairing code: make a new code at the message step", () => {
    const vps = attempt({ product: "hermes", auth_mode: "token", pairing_expires_at: at(10) });
    const before = panelView({ tile: tile("hermes"), attempt: vps, acted: { message: true }, now: Date.parse(at(9)) });
    expect(before.failure).toBeNull();
    const after = panelView({ tile: tile("hermes"), attempt: vps, acted: { message: true }, now: Date.parse(at(11)) });
    expect(after.failure).toMatchObject({ kind: "expired", stage: "message", retry: "new_code" });
    expect(after.primary).toBe("new_code");
    // Once registered, an old code no longer matters.
    expect(panelView({ tile: tile("hermes"), attempt: { ...vps, phase: "connected", ...registered }, acted: {}, now: Date.parse(at(20)) }).failure).toBeNull();
    expect(minutesLeft(vps, Date.parse(at(2)))).toBe(8);
  });

  it("cancelled or closed before registration: start again", () => {
    const v = panelView({ tile: tile("muse"), attempt: attempt({ product: "muse", phase: "failed", error_code: "cancelled" }), acted: {} });
    expect(v.failure).toMatchObject({ kind: "closed", stage: "connector", retry: "start_again" });
    expect(v.failure?.body).toContain("cancelled");
  });
});

describe("live progress", () => {
  it("lists the API phases, hides Testing wake until reached, and marks the current one", () => {
    expect(progressItems(attempt()).map((p) => [p.label, p.state])).toEqual([
      ["Waiting for your agent…", "current"],
      ["Authorized", "todo"],
      ["Checking tools", "todo"],
      ["Connected", "todo"],
    ]);
    const testing = attempt({ phase: "testing_wake", phase_timestamps: { waiting: T0, authorized: at(1), checking_tools: at(2), connected: at(2), testing_wake: at(3) } });
    expect(progressItems(testing).map((p) => [p.phase, p.state])).toEqual([
      ["waiting", "done"],
      ["authorized", "done"],
      ["checking_tools", "done"],
      ["testing_wake", "current"],
      ["connected", "todo"],
    ]);
    expect(progressItems(attempt({ phase: "connected" })).every((p) => p.state === "done")).toBe(true);
  });

  it("counts minutes to the deadline only while registration is open", () => {
    expect(minutesLeft(attempt(), Date.parse(at(5)))).toBe(25);
    expect(minutesLeft(attempt(), Date.parse(at(29.5)))).toBe(1);
    expect(minutesLeft(attempt(), Date.parse(at(31)))).toBeNull();
    expect(minutesLeft(attempt({ phase: "connected" }), Date.parse(at(1)))).toBeNull();
  });

  it("keeps the newest copy when SSE and a fetch race", () => {
    const old = attempt({ updated_at: at(1), phase: "authorized" });
    const fresh = attempt({ updated_at: at(2), phase: "connected" });
    expect(newerAttempt(fresh, old)).toBe(fresh);
    expect(newerAttempt(old, fresh)).toBe(fresh);
    expect(newerAttempt(undefined, old)).toBe(old);
    // Events carry the non-owner view: the owner's setup message (with a VPS code) is kept.
    const owner = attempt({ updated_at: at(1), setup_message: "with code dvp_1" });
    expect(newerAttempt(owner, attempt({ updated_at: at(2), setup_message: "Open this attempt as the owner" }), true).setup_message).toBe("with code dvp_1");
  });
});

describe("delivery labels", () => {
  it("uses plain words for each verified mode and does not claim one before it is verified", () => {
    expect(deliveryLabel("wakes_on_handoff")).toEqual({ label: "Wakes on handoff", verified: true });
    expect(deliveryLabel("checks_on_schedule")).toEqual({ label: "Checks on a schedule", verified: true });
    expect(deliveryLabel("checks_when_asked")).toEqual({ label: "Checks when asked", verified: true });
    expect(deliveryLabel("unverified", "Delivery verification pending")).toEqual({ label: "Delivery not tested yet", verified: false });
    expect(Object.keys(DELIVERY_LABEL)).toHaveLength(5);
    // A mode this build does not know yet uses the server's words and never counts as verified.
    expect(deliveryLabel("wakes_by_pigeon" as never, "Wakes by pigeon")).toEqual({ label: "Wakes by pigeon", verified: false });
  });
});

describe("Grok deep link", () => {
  it("encodes the prompt for grokbot:// and targets the primary Bot without an id", () => {
    const link = grokPromptLink(grokConnectorPrompt("https://demarly.test/mcp/l/lnk_1?x=1&y=2"));
    expect(link).toBe(
      "grokbot://app/v1/prompt?text=Add%20Demarly%20as%20a%20remote%20MCP%20connector%20at%20https%3A%2F%2Fdemarly.test%2Fmcp%2Fl%2Flnk_1%3Fx%3D1%26y%3D2%20using%20OAuth.",
    );
    expect(decodeURIComponent(link!.split("text=")[1])).toBe(grokConnectorPrompt("https://demarly.test/mcp/l/lnk_1?x=1&y=2"));
    expect(grokPromptLink("hi\nthere #1", "bot 7")).toBe("grokbot://app/v1/prompt?id=bot%207&text=hi%0Athere%20%231");
  });

  it("caps the text at 1,000 characters, counting characters not bytes", () => {
    expect(GROK_PROMPT_MAX).toBe(1000);
    expect(grokPromptLink("a".repeat(1000))).not.toBeNull();
    expect(grokPromptLink("a".repeat(1001))).toBeNull();
    expect(grokPromptLink("é".repeat(1000))).not.toBeNull();
    expect(grokPromptLink("\u{1F600}".repeat(1000))).not.toBeNull();
    expect(grokPromptLink("   ")).toBeNull();
  });
});

describe("VPS message and saved progress", () => {
  it("appends the private credential to the API's setup message", () => {
    const m = vpsMessage("Connect to my Demarly workspace.", "dmr_secret");
    expect(m.startsWith("Connect to my Demarly workspace.")).toBe(true);
    expect(m).toContain("Bearer): dmr_secret");
    expect(m).toContain("Keep it out of replies");
  });

  it("parses saved progress defensively and forgets one attempt everywhere", () => {
    expect(parseProgress(null).attempts).toEqual({});
    expect(parseProgress("{bad").acted).toEqual({});
    const p = parseProgress(JSON.stringify({ attempts: { openai_dot: "c1", hermes: "c2" }, acted: { c1: { connector: true } }, consentDismissed: { c1: T0 } }));
    const f = forgetAttempt(p, "c1");
    expect(f.attempts).toEqual({ hermes: "c2" });
    expect(f.acted).toEqual({});
    expect(f.consentDismissed).toEqual({});
  });
});
