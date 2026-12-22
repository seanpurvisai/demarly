import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { AgentLogo, agentTone, agentToneStyle } from "./agent-logo";
import { products, selectableProducts } from "./products";

const tone = (style: React.CSSProperties) => (style as Record<string, string>)["--agent-tone"];

describe("AgentLogo provider tones", () => {
  it("gives every product a tone and keeps its accessible name", () => {
    for (const product of selectableProducts) {
      const { unmount } = render(<AgentLogo product={product} size={48} />);
      const logo = screen.getByRole("img", { name: products[product].label });
      expect(logo.dataset.agentTone).toBe(agentTone({ product }));
      expect(logo.dataset.emblem).toBe(product);
      expect(logo.style.getPropertyValue("--agent-tone")).toBe(tone(agentToneStyle({ product })));
      unmount();
    }
  });

  it("groups vendor families and keeps the requested tints apart", () => {
    expect(agentTone({ product: "claude_code" })).toBe("claude");
    expect(agentTone({ product: "claude_duet" })).toBe("claude");
    expect(agentTone({ product: "grok_build" })).toBe("grok");
    expect(agentTone({ product: "muse_code" })).toBe("muse");
    expect(new Set((["chatgpt", "codex", "muse", "claude", "grok_bot"] as const).map((product) => agentTone({ product })))).toHaveProperty("size", 5);
    expect(agentTone({ product: "not-a-product" as never })).toBe("neutral");
    expect(agentTone({ is_orchestrator: true })).toBe("demarly");
  });

  it("hands map cards a CSS variable, using a Demarly-run agent's own colour", () => {
    expect(tone(agentToneStyle({ product: "codex" }))).toBe("var(--agent-tone-codex)");
    expect(tone(agentToneStyle({ link_kind: "grok" }))).toBe("var(--agent-tone-grok)");
    expect(tone(agentToneStyle({ adapter_type: "boat_managed", managed: { state: "ready", model_id: "", color: "lagoon", operation_id: null, error_code: null } }))).toBe("var(--managed-lagoon)");
    expect(tone(agentToneStyle({ adapter_type: "boat_managed", managed: { state: "ready", model_id: "", color: "x);}", operation_id: null, error_code: null } }))).toBe("var(--managed-slate)");
  });

  it("keeps small marks flat: tone attribute only, no glass casing", () => {
    render(<AgentLogo product="claude" size={24} />);
    const logo = screen.getByRole("img", { name: "Claude" });
    expect(logo.dataset.agentTone).toBe("claude");
    expect(logo.dataset.emblem).toBeUndefined();
  });
});
