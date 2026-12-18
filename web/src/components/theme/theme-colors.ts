"use client";
// Theme colours for canvas, SVG and other code that cannot use Tailwind classes.
//
//   const c = useThemeColors(["--foreground", "--rule-strong", "--accent", "--surface"]);
//   ctx.strokeStyle = c["--rule-strong"];   // redraw when `c` changes
//
// Values are the computed CSS values (hex or rgb()/rgb(... / a)), which canvas accepts as-is.
// They re-read whenever data-theme changes on <html> (or on `scope`, for a themed subtree).
import { useEffect, useState } from "react";

import { THEME_ATTRIBUTE } from "@/components/theme/theme-core";

/** One CSS custom property, resolved on `el` (default <html>). Empty string when unset. */
export function readThemeColor(name: string, el?: Element | null): string {
  if (typeof window === "undefined") return "";
  const target = el ?? document.documentElement;
  return getComputedStyle(target).getPropertyValue(name).trim();
}

/** Calls `onChange` whenever data-theme changes on <html> or any element. Returns an unsubscribe. */
export function onThemeChange(onChange: () => void): () => void {
  if (typeof MutationObserver === "undefined") return () => undefined;
  const observer = new MutationObserver((records) => {
    if (records.some((r) => r.attributeName === THEME_ATTRIBUTE)) onChange();
  });
  observer.observe(document.documentElement, { attributes: true, attributeFilter: [THEME_ATTRIBUTE], subtree: true });
  return () => observer.disconnect();
}

function readAll(names: readonly string[], el?: Element | null): Record<string, string> {
  const out: Record<string, string> = {};
  for (const n of names) out[n] = readThemeColor(n, el);
  return out;
}

/**
 * Resolved values for the given CSS variables, updated on theme change. Returns empty strings
 * on the server and the first client render; skip drawing until a value is non-empty.
 * Pass a stable array (a module constant) so the effect does not re-run every render.
 */
export function useThemeColors<T extends string>(names: readonly T[], scope?: Element | null): Record<T, string> {
  const [colors, setColors] = useState<Record<string, string>>(() => Object.fromEntries(names.map((n) => [n, ""])));
  const key = names.join("|");
  useEffect(() => {
    const list = key.split("|");
    const update = () => setColors(readAll(list, scope));
    update();
    return onThemeChange(update);
  }, [key, scope]);
  return colors as Record<T, string>;
}
