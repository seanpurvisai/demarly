import type { CSSProperties } from "react";
import { Blocks } from "lucide-react";

import { BrandMark } from "@/components/shell/brand";
import "./agent-logo.css";
import { ManagedMark } from "./managed-mark";
import { managedColor } from "./managed-model";
import { products, resolveProduct, type ProductIdentity } from "./products";

// Official product marks, served from /public/logos/agents (see THIRD_PARTY_NOTICES.md).
// The bevel and tint belong to the tile, never to the vendor artwork.
// "mono" marks are single-colour: drawn as a CSS mask so they take the text colour in both themes.
// "color" marks carry their own brand colours and are shown as they are.
const logoFiles: Record<string, { file: string; mode: "mono" | "color" }> = {
  claude: { file: "claude-color", mode: "color" },
  claude_code: { file: "claudecode-color", mode: "color" },
  claude_duet: { file: "claude-duet", mode: "color" },
  chatgpt: { file: "openai", mode: "mono" },
  openai_dot: { file: "openai-dot", mode: "mono" },
  codex: { file: "codex-color", mode: "color" },
  grok_bot: { file: "grokbot", mode: "mono" },
  grok_build: { file: "grok", mode: "mono" },
  muse: { file: "muse-color", mode: "color" },
  muse_code: { file: "muse-color", mode: "color" },
  gemini: { file: "gemini-color", mode: "color" },
  antigravity: { file: "antigravity-color", mode: "color" },
  cursor: { file: "cursor", mode: "mono" },
  hermes: { file: "hermesagent", mode: "mono" },
  hermes_cli: { file: "hermesagent", mode: "mono" },
  openclaw: { file: "openclaw-color", mode: "color" },
  opencode: { file: "opencode", mode: "mono" },
};

/**
 * Each product's glass tint. One tone per vendor family, so related products read as kin.
 * The colours live in globals.css as --agent-tone-<tone>, per theme.
 */
const productTones = {
  claude: "claude", claude_code: "claude", claude_duet: "claude",
  chatgpt: "chatgpt", openai_dot: "openai-dot", codex: "codex",
  grok_bot: "grok", grok_build: "grok",
  muse: "muse", muse_code: "muse",
  gemini: "gemini", antigravity: "antigravity", cursor: "neutral", hermes: "hermes", hermes_cli: "hermes",
  openclaw: "openclaw", opencode: "neutral", custom: "neutral",
  demarly: "demarly", managed: "managed",
} as const satisfies Record<keyof typeof products, string>;

export type AgentTone = (typeof productTones)[keyof typeof productTones];

/** The tone key an agent's emblem uses: what `data-agent-tone` carries. */
export function agentTone(identity: ProductIdentity): AgentTone {
  return productTones[resolveProduct(identity)];
}

/**
 * Hands an agent's provider colour to anything outside the logo, such as a map card.
 * Spread it into `style`, then read `var(--agent-tone)` in CSS. A Demarly-run agent takes its own colour.
 */
export function agentToneStyle(identity: ProductIdentity): CSSProperties {
  const product = resolveProduct(identity);
  const value = product === "managed"
    ? `var(--managed-${managedColor(identity.managed)})`
    : `var(--agent-tone-${productTones[product]})`;
  return { "--agent-tone": value } as CSSProperties;
}

/** The emblem fills 72% of its tile, leaving clear space of more than 12.5% of its size on each side. */
const MANAGED_SCALE = 0.72;
/** The emblem's floor. Tiles too small to hold it at 16px drop the tile and show the bare emblem. */
const MANAGED_MIN = 16;

/**
 * `working` pulses a managed agent's node square. Pass it only where a status word sits beside the logo.
 */
export function AgentLogo({ size = 36, working = false, ...identity }: ProductIdentity & { size?: number; working?: boolean }) {
  const product = resolveProduct(identity);
  const { mark } = products[product];
  const colorId = product === "managed" ? managedColor(identity.managed) : null;
  const label = colorId ? `${products[product].label}, ${colorId}` : products[product].label;
  const glyph = Math.round(size * 0.6);
  const bare = mark === "managed" && Math.round(size * MANAGED_SCALE) < MANAGED_MIN;
  const logo = logoFiles[product];
  const url = logo ? `/logos/agents/${logo.file}.svg` : null;
  return (
    <span
      role="img"
      aria-label={label}
      title={label}
      data-agent-logo={mark}
      data-emblem={size >= 32 ? product : undefined}
      data-agent-tone={productTones[product]}
      className={`inline-flex shrink-0 items-center justify-center ${bare ? "" : "border"} ${mark === "demarly" ? "border-accent/30 bg-selected text-accent" : bare ? "text-foreground" : "border-rule bg-surface-muted text-foreground"}`}
      style={bare ? { width: Math.max(size, MANAGED_MIN), height: Math.max(size, MANAGED_MIN) } : { ...agentToneStyle(identity), width: size, height: size, borderRadius: Math.round(size * 0.24) }}
    >
      {mark === "demarly" ? (
        <BrandMark size={glyph} />
      ) : mark === "managed" ? (
        <ManagedMark size={bare ? Math.max(size, MANAGED_MIN) : Math.round(size * MANAGED_SCALE)} color={colorId} working={working} />
      ) : !logo || !url ? (
        <Blocks aria-hidden="true" size={glyph} strokeWidth={1.7} />
      ) : logo.mode === "color" ? (
        // eslint-disable-next-line @next/next/no-img-element -- tiny static SVG; next/image adds nothing here
        <img aria-hidden="true" alt="" src={url} width={glyph} height={glyph} draggable={false} />
      ) : (
        <span
          aria-hidden="true"
          style={{
            width: glyph,
            height: glyph,
            backgroundColor: "currentColor",
            maskImage: `url(${url})`,
            WebkitMaskImage: `url(${url})`,
            maskSize: "contain",
            WebkitMaskSize: "contain",
            maskRepeat: "no-repeat",
            WebkitMaskRepeat: "no-repeat",
            maskPosition: "center",
            WebkitMaskPosition: "center",
          }}
        />
      )}
    </span>
  );
}
