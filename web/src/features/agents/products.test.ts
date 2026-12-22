import { describe, expect, it } from "vitest";
import { products, resolveProduct } from "./products";

describe("agent logos", () => {
  it("resolves each supported product to its mark", () => {
    for (const [mark, ids] of Object.entries({
      claude: ["claude", "claude_code"], openai: ["chatgpt", "codex"],
      "claude-duet": ["claude_duet"], "openai-dot": ["openai_dot"],
      grok: ["grok_bot", "grok_build"], meta: ["muse", "muse_code"], nous: ["hermes", "hermes_cli"],
      antigravity: ["antigravity"], cursor: ["cursor"], gemini: ["gemini"], openclaw: ["openclaw"], opencode: ["opencode"], custom: ["custom"],
    })) {
      for (const id of ids) expect(products[resolveProduct({ adapter_config: { product: id } })].mark).toBe(mark);
    }
  });
  it("honors the orchestrator, then the explicit product, then the link default", () => {
    expect(resolveProduct({ is_orchestrator: true, product: "codex" })).toBe("demarly");
    expect(resolveProduct({ product: "claude_duet", link_kind: "grok" })).toBe("claude_duet");
    expect(resolveProduct({ link_kind: "grok" })).toBe("grok_bot");
    expect(resolveProduct({ link_kind: "bridge" })).toBe("custom");
    expect(resolveProduct({ link_kind: "chatgpt" })).toBe("chatgpt");
  });
  it("uses the generic mark for unknown, malformed or missing identities", () => {
    for (const product of ["future", "constructor", 123, null]) {
      expect(resolveProduct({ adapter_config: { product } })).toBe("custom");
    }
  });
});
