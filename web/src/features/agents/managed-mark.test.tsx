import { readFileSync } from "node:fs";
import { join } from "node:path";

import { cleanup, render } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { AgentLogo } from "./agent-logo";
import { ManagedMark, THREAD_NODE_PATHS } from "./managed-mark";
import { MANAGED_COLOR_IDS } from "./managed-model";

const here = join(process.cwd(), "src", "features", "agents");
const brand = join(process.cwd(), "public", "brand");

function luminance(hex: string): number {
  const [r, g, b] = [1, 3, 5].map((i) => {
    const c = parseInt(hex.slice(i, i + 2), 16) / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}
function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}
/** The custom properties declared in one theme block of managed-colors.css. */
function themeVars(css: string, selector: string): Record<string, string> {
  const start = css.indexOf(selector);
  const block = css.slice(css.indexOf("{", start) + 1, css.indexOf("}", start));
  return Object.fromEntries([...block.matchAll(/--managed-([\w-]+):\s*(#[0-9a-f]{6})/gi)].map((m) => [m[1], m[2].toLowerCase()]));
}

describe("ManagedMark", () => {
  afterEach(cleanup);

  it("draws the thread node: four filled paths and its colour id", () => {
    const { container } = render(<ManagedMark color="lagoon" />);
    const svg = container.querySelector("svg")!;
    expect(svg.getAttribute("data-managed-color")).toBe("lagoon");
    expect(svg.getAttribute("viewBox")).toBe("0 0 100 100");
    const paths = [...svg.querySelectorAll("path")];
    expect(paths).toHaveLength(4);
    expect(paths.map((p) => p.getAttribute("d"))).toEqual([
      THREAD_NODE_PATHS.thread,
      THREAD_NODE_PATHS.node,
      THREAD_NODE_PATHS.body,
      THREAD_NODE_PATHS.eyes,
    ]);
    expect(paths.map((p) => p.getAttribute("fill"))).toEqual(["currentColor", "currentColor", "currentColor", "var(--managed-eye)"]);
    expect(paths[0].getAttribute("opacity")).toBe("0.55");
    expect(svg.querySelector("[stroke]")).toBeNull();
  });

  it("falls back to slate for an unknown colour", () => {
    const { container } = render(<ManagedMark color="neon" />);
    expect(container.querySelector("svg")!.getAttribute("data-managed-color")).toBe("slate");
  });

  it("is decorative unless it is given a label", () => {
    const { container, rerender } = render(<ManagedMark />);
    expect(container.querySelector("svg")!.getAttribute("aria-hidden")).toBe("true");
    rerender(<ManagedMark label="Demarly agent, lime" />);
    const svg = container.querySelector("svg")!;
    expect(svg.getAttribute("role")).toBe("img");
    expect(svg.getAttribute("aria-label")).toBe("Demarly agent, lime");
    expect(svg.getAttribute("aria-hidden")).toBeNull();
  });

  it("marks only the node square for the working pulse", () => {
    const { container, rerender } = render(<ManagedMark />);
    expect(container.querySelector("svg")!.hasAttribute("data-working")).toBe(false);
    rerender(<ManagedMark working />);
    expect(container.querySelector("svg")!.hasAttribute("data-working")).toBe(true);
    const node = container.querySelectorAll(".managed-node");
    expect(node).toHaveLength(1);
    expect(node[0].getAttribute("d")).toBe(THREAD_NODE_PATHS.node);
  });

  it("pulses gently and stops under reduced motion", () => {
    const css = readFileSync(join(here, "managed-colors.css"), "utf8");
    expect(css).toMatch(/\.managed-ink\[data-working\] \.managed-node \{\s*animation: managed-node-pulse 1\.6s var\(--ease\)/);
    expect(css).toMatch(/prefers-reduced-motion: reduce\)\s*\{\s*\.managed-ink\[data-working\] \.managed-node \{ animation: none; \}/);
  });
});

describe("emblem colours", () => {
  const css = readFileSync(join(here, "managed-colors.css"), "utf8");
  for (const [theme, selector] of [["dark", ":root,"], ["light", '[data-theme="light"]']] as const) {
    it(`gives every colour eyes at 3:1 or better in ${theme}`, () => {
      const vars = themeVars(css, selector);
      expect(vars.eye).toBeTruthy();
      for (const id of MANAGED_COLOR_IDS) {
        expect(vars[id], id).toBeTruthy();
        expect(contrast(vars[id], vars.eye), `${theme} ${id}`).toBeGreaterThanOrEqual(3);
      }
    });
  }
});

describe("AgentLogo with the emblem", () => {
  afterEach(cleanup);
  const managed = { state: "ready" as const, model_id: "m", color: "jade", operation_id: null, error_code: null };

  it("fills 72% of the tile at list, map and chip sizes", () => {
    for (const size of [26, 36, 48]) {
      const { container } = render(<AgentLogo adapter_type="boat_managed" managed={managed} size={size} />);
      expect(container.querySelector("svg")!.getAttribute("width")).toBe(String(Math.round(size * 0.72)));
      cleanup();
    }
  });

  it("drops the tile rather than shrink the emblem below 16px", () => {
    const { container } = render(<AgentLogo adapter_type="boat_managed" managed={managed} size={18} />);
    const tile = container.querySelector("[data-agent-logo='managed']") as HTMLElement;
    expect(tile.className).not.toMatch(/\bborder\b/);
    expect(Number(container.querySelector("svg")!.getAttribute("width"))).toBeGreaterThanOrEqual(16);
  });

  it("passes working through, and never pulses a third-party logo", () => {
    const { container } = render(<AgentLogo adapter_type="boat_managed" managed={managed} working />);
    expect(container.querySelector("svg[data-working]")).toBeTruthy();
    cleanup();
    const other = render(<AgentLogo product="claude" working />);
    expect(other.container.querySelector(".managed-node")).toBeNull();
  });
});

describe("static emblem files", () => {
  for (const file of ["thread-node.svg", "thread-node-lime.svg", "thread-node-reverse.svg"]) {
    it(`${file} matches ManagedMark's paths`, () => {
      const svg = readFileSync(join(brand, file), "utf8");
      for (const d of Object.values(THREAD_NODE_PATHS)) expect(svg).toContain(`d="${d}"`);
      expect(svg).not.toMatch(/stroke|gradient|filter/i);
    });
  }
});
