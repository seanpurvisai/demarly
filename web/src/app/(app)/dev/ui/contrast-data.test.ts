import { readFileSync } from "node:fs";
import { expect, it } from "vitest";

import { THEME_COLOR } from "@/components/theme/theme-core";
import { contrastRows } from "./contrast-data";

const css = readFileSync("src/app/globals.css", "utf8");
for (const theme of ["dark", "light"] as const) {
  it("keeps the " + theme + " theme readable, including translucent states", () => {
    const block = css.split('[data-theme="' + theme + '"] {')[1].split("}")[0];
    const vars = new Map([...block.matchAll(/--([\w-]+):\s*([^;]+);/g)].map((m) => [m[1], m[2]]));
    expect(vars.get("sunken")).toBe(THEME_COLOR[theme]);
    const rows = contrastRows((key) => vars.get(key) ?? "");
    for (const { fg, bg, ratio, need } of rows) {
      expect(ratio, fg + " on " + bg).toBeGreaterThanOrEqual(need);
    }
  });
}
