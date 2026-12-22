import type { PageSummary } from "./types";

type Item = Pick<PageSummary, "id" | "kind" | "parent_id" | "slug">;

// One ink per top-level section, shared by the explorer, note links and graph nodes. The values are
// the --kb-ink-* variables in section-colors.css, so both themes and the canvas read one source.
const TONES = ["aqua", "coral", "rose", "blue", "gold", "jade", "leaf", "amber"] as const;

export type Ink = (typeof TONES)[number] | "source" | "index";
export type InkVar = `--kb-ink-${Ink}`;

export const INKS: readonly Ink[] = [...TONES, "source", "index"];

/** Usual section names keep a fixed ink. Any other section gets a stable one from its slug. */
const KNOWN = new Map<string, Ink>([
  ["company", "gold"],
  ["sales", "gold"],
  ["product", "blue"],
  ["customers", "jade"],
  ["go-to-market", "coral"],
  ["operations", "leaf"],
  ["engineering", "aqua"],
  ["agent-playbooks", "amber"],
  ["meetings-and-decisions", "rose"],
]);

function inkFor(item: Item): Ink {
  if (item.kind !== "page") return item.kind;
  const known = KNOWN.get(item.slug);
  if (known) return known;
  const hash = Array.from(item.slug).reduce((sum, c) => (sum * 31 + c.charCodeAt(0)) >>> 0, 0);
  return TONES[hash % TONES.length];
}

/** The ink of every page, taken from its topmost ancestor. Missing parents and cycles are safe. */
export function sectionColors(items: readonly Item[]): Map<string, Ink> {
  const byId = new Map(items.map((item) => [item.id, item]));
  const colors = new Map<string, Ink>();
  for (const item of items) {
    let root = item;
    const seen = new Set<string>();
    while (root.parent_id && byId.has(root.parent_id) && !seen.has(root.parent_id)) {
      seen.add(root.id);
      root = byId.get(root.parent_id)!;
    }
    colors.set(item.id, inkFor(root));
  }
  return colors;
}

export const inkVar = (ink: Ink): InkVar => `--kb-ink-${ink}`;

/** CSS colour for a page's ink. Unknown pages use the neutral one. */
export const sectionInk = (ink: Ink = "index") => `var(${inkVar(ink)})`;
