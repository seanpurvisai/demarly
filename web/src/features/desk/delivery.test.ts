import { describe, expect, it } from "vitest";

import type { Agent } from "@/features/agents/types";
import { manualDeliveryNotice } from "./delivery";

describe("manualDeliveryNotice", () => {
  const grok = { id: "grok-id", product: "grok_bot", delivery_mode: "checks_when_asked" } as const;
  const dot = { id: "dot-id", product: "openai_dot", delivery_mode: "checks_when_asked" } as const;

  it("shows pickup instructions and links Grok Bot to its reconnect setup", () => {
    expect(manualDeliveryNotice({ state: "queued", wake: null }, "Grok Bot", grok)).toEqual({
      text: "Grok Bot won't see this until you open Grok Bot and tell it to check its Demarly inbox.",
      setupHref: "/agents/new?agent=grok_bot&reconnect=grok-id",
    });
    expect(manualDeliveryNotice({ state: "sent", wake: "none" }, "Dot", dot)?.setupHref).toBeNull();
  });

  it("uses the no-wake receipt before the roster loads and clears the notice after acceptance", () => {
    expect(manualDeliveryNotice({ state: "sent", wake: "none" }, "Dot", null)?.text).toContain("open Dot");
    expect(manualDeliveryNotice({ state: "accepted", wake: "none" }, "Dot", dot)).toBeNull();
  });

  it("does not tell founders to poke an agent that checks on a schedule", () => {
    const scheduled: Pick<Agent, "id" | "product" | "delivery_mode"> = { ...dot, delivery_mode: "checks_on_schedule" };
    expect(manualDeliveryNotice({ state: "sent", wake: "none" }, "Dot", scheduled)).toBeNull();
  });
});
