"use client";
// Theme state for the app. Mounted once in the root layout; read it anywhere with useTheme():
//
//   const { theme, preference, setPreference } = useTheme();
//   theme        "dark" | "light"   what is on <html> now
//   preference   "dark" | "light" | "system"   what the person chose (null until hydrated)
//
// The inline script (THEME_SCRIPT) has already set data-theme before first paint; this provider
// keeps it in sync with the stored choice, the OS setting (for "system") and other tabs.
import { createContext, useCallback, useContext, useEffect, useMemo, useSyncExternalStore, type ReactNode } from "react";

import {
  applyTheme,
  readPreference,
  resolveTheme,
  systemPrefersDark,
  THEME_STORAGE_KEY,
  writePreference,
  type Theme,
  type ThemePreference,
} from "@/components/theme/theme-core";

type ThemeApi = {
  /** The theme on <html>. "dark" until the client has hydrated. */
  theme: Theme;
  /** The stored choice; null during server render and the first client render. */
  preference: ThemePreference | null;
  setPreference: (preference: ThemePreference) => void;
};

const ThemeContext = createContext<ThemeApi | null>(null);

// ---- preference store (localStorage, other tabs, in-memory fallback when storage is blocked) ----
const listeners = new Set<() => void>();
let memoryPreference: ThemePreference | null = null;

function storage(): Storage | null {
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

function subscribePreference(onChange: () => void) {
  listeners.add(onChange);
  const onStorage = (e: StorageEvent) => {
    if (e.key === null || e.key === THEME_STORAGE_KEY) onChange();
  };
  window.addEventListener("storage", onStorage);
  return () => {
    listeners.delete(onChange);
    window.removeEventListener("storage", onStorage);
  };
}

function getPreference(): ThemePreference {
  return memoryPreference ?? readPreference(storage());
}

function subscribeSystem(onChange: () => void) {
  if (!window.matchMedia) return () => undefined;
  const mq = window.matchMedia("(prefers-color-scheme: dark)");
  mq.addEventListener("change", onChange);
  return () => mq.removeEventListener("change", onChange);
}

export function ThemeProvider({ children }: { children: ReactNode }) {
  const preference = useSyncExternalStore<ThemePreference | null>(subscribePreference, getPreference, () => null);
  const systemDark = useSyncExternalStore(subscribeSystem, () => systemPrefersDark(window), () => true);
  const theme: Theme = preference ? resolveTheme(preference, systemDark) : "dark";

  useEffect(() => {
    if (preference) applyTheme(document.documentElement, theme);
  }, [preference, theme]);

  const setPreference = useCallback((next: ThemePreference) => {
    memoryPreference = writePreference(storage(), next) ? null : next;
    listeners.forEach((l) => l());
  }, []);

  const value = useMemo<ThemeApi>(() => ({ theme, preference, setPreference }), [theme, preference, setPreference]);
  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>;
}

const FALLBACK: ThemeApi = { theme: "dark", preference: null, setPreference: () => undefined };

/** Current theme and the setter. Outside the provider (tests, isolated stories) it reports dark. */
export function useTheme(): ThemeApi {
  return useContext(ThemeContext) ?? FALLBACK;
}
