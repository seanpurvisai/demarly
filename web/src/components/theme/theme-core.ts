// Theme logic shared by the pre-paint script, the provider and the tests. Plain module (no
// "use client") so the root layout, a server component, can embed THEME_SCRIPT.
//
// The theme is `data-theme="dark" | "light"` on <html>. The stored preference has three
// values: "dark", "light" and "system" (follow prefers-color-scheme). Dark is the default
// when nothing is stored and when storage is unavailable.

export const THEME_STORAGE_KEY = "demarly-theme";
export const THEME_ATTRIBUTE = "data-theme";

export type Theme = "dark" | "light";
export type ThemePreference = Theme | "system";

export const THEME_PREFERENCES: readonly ThemePreference[] = ["dark", "light", "system"] as const;
export const DEFAULT_PREFERENCE: ThemePreference = "dark";

/** Browser chrome colour per theme (the app frame, `--sunken`). */
export const THEME_COLOR: Record<Theme, string> = { dark: "#100c0b", light: "#efe8dd" };

export const THEME_LABEL: Record<ThemePreference, string> = { dark: "Dark", light: "Light", system: "System" };

export function isThemePreference(value: unknown): value is ThemePreference {
  return value === "dark" || value === "light" || value === "system";
}

/** Anything unknown (null, a stale value, a hand-edited key) falls back to the default. */
export function parsePreference(value: unknown): ThemePreference {
  return isThemePreference(value) ? value : DEFAULT_PREFERENCE;
}

export function resolveTheme(preference: ThemePreference, systemPrefersDark: boolean): Theme {
  if (preference === "system") return systemPrefersDark ? "dark" : "light";
  return preference;
}

type StorageLike = Pick<Storage, "getItem" | "setItem" | "removeItem">;

/** Reads the stored preference. Private windows and blocked storage throw: treat as unset. */
export function readPreference(storage: StorageLike | null | undefined): ThemePreference {
  try {
    return parsePreference(storage?.getItem(THEME_STORAGE_KEY));
  } catch {
    return DEFAULT_PREFERENCE;
  }
}

/** Stores the preference. Returns false when storage is unavailable (the choice then lasts for the tab). */
export function writePreference(storage: StorageLike | null | undefined, preference: ThemePreference): boolean {
  try {
    if (!storage) return false;
    storage.setItem(THEME_STORAGE_KEY, preference);
    return true;
  } catch {
    return false;
  }
}

export function systemPrefersDark(win: Pick<Window, "matchMedia"> | undefined): boolean {
  try {
    // No matchMedia (very old browsers, some test environments): keep the dark default.
    return win?.matchMedia ? win.matchMedia("(prefers-color-scheme: dark)").matches : true;
  } catch {
    return true;
  }
}

/** Puts the theme on the root element: attribute, color-scheme, and the browser chrome colour. */
export function applyTheme(root: HTMLElement, theme: Theme): void {
  root.setAttribute(THEME_ATTRIBUTE, theme);
  root.style.colorScheme = theme;
  const doc = root.ownerDocument;
  const meta = doc?.querySelector('meta[name="theme-color"]');
  if (meta) meta.setAttribute("content", THEME_COLOR[theme]);
}

/**
 * Inline script for <head>: runs before first paint so the page never flashes the wrong theme.
 * It repeats the logic above in plain ES5 (it cannot import). Tests check that both agree.
 */
export function scriptString(value: string): string {
  // Prevent a string from ending the HTML script element before JS parses it.
  return JSON.stringify(value).replace(/</g, "\\u003c");
}

export const THEME_SCRIPT = `(function(){try{var d=document.documentElement,k=${scriptString(
  THEME_STORAGE_KEY,
)},p=null;try{p=localStorage.getItem(k)}catch(e){}if(p!=="dark"&&p!=="light"&&p!=="system")p=${scriptString(
  DEFAULT_PREFERENCE,
)};var t=p;if(p==="system"){t=window.matchMedia&&!window.matchMedia("(prefers-color-scheme: dark)").matches?"light":"dark"}d.setAttribute(${scriptString(
  THEME_ATTRIBUTE,
)},t);d.style.colorScheme=t;var m=document.querySelector('meta[name="theme-color"]');if(m)m.setAttribute("content",t==="light"?${scriptString(
  THEME_COLOR.light,
)}:${scriptString(THEME_COLOR.dark)})}catch(e){}})();`;
