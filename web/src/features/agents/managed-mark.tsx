import { cn } from "@/lib/utils";

import "./managed-colors.css";
import { managedColor } from "./managed-model";

// The thread node: the agent emblem for a Demarly-run agent. A soft tile body with the woven D's
// squared top-left corner, punch-card slot eyes, and the D's thread bar stood upright as an antenna
// that ends in the brand's square node. Body and node take the agent's colour; the antenna is the
// same colour at 55%; the eyes take --managed-eye so they contrast with the body in both themes.
// Drawn on a 100-unit grid; it holds up at 16px.
const THREAD = "M47 14H53V30H47Z";
const NODE = "M42 4H58V18H42Z";
const BODY = "M14 30H76C83.7 30 90 36.3 90 44V78C90 85.7 83.7 92 76 92H24C18.5 92 14 87.5 14 82Z";
const EYES = "M40 46H43.5Q45.5 46 45.5 48V63Q45.5 65 43.5 65H40Q38 65 38 63V48Q38 46 40 46ZM60 46H63.5Q65.5 46 65.5 48V63Q65.5 65 63.5 65H60Q58 65 58 63V48Q58 46 60 46Z";

/** The emblem's path data, exported so tests can hold the static files in public/brand to it. */
export const THREAD_NODE_PATHS = { thread: THREAD, node: NODE, body: BODY, eyes: EYES } as const;

/**
 * The thread node, the single drawing of the agent emblem. `color` is a colour id; the theme
 * supplies the value. Decorative by default; pass `label` when it stands alone and must be read.
 * `working` gently pulses the node square only (never the shape); always show a status word beside it.
 */
export function ManagedMark({
  size = 24,
  color,
  className,
  label,
  working = false,
}: {
  size?: number;
  color?: string | null;
  className?: string;
  label?: string;
  working?: boolean;
}) {
  const id = managedColor(color ? { color } : null);
  return (
    <svg
      viewBox="0 0 100 100"
      width={size}
      height={size}
      data-managed-color={id}
      data-working={working || undefined}
      {...(label ? { role: "img", "aria-label": label } : { "aria-hidden": true })}
      className={cn("managed-ink shrink-0", className)}
    >
      <path d={THREAD} fill="currentColor" opacity={0.55} />
      <path className="managed-node" d={NODE} fill="currentColor" />
      <path d={BODY} fill="currentColor" />
      <path d={EYES} fill="var(--managed-eye)" />
    </svg>
  );
}

/** A small filled square for a colour choice. Pair it with the colour's name in words. */
export function ManagedSwatch({ color }: { color: string }) {
  return <span className="managed-swatch" data-managed-color={managedColor({ color })} aria-hidden="true" />;
}
