import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  applyTheme,
  DEFAULT_PREFERENCE,
  parsePreference,
  readPreference,
  resolveTheme,
  scriptString,
  THEME_COLOR,
  THEME_SCRIPT,
  THEME_STORAGE_KEY,
  writePreference,
} from "@/components/theme/theme-core";
import { ThemeProvider, useTheme } from "@/components/theme/theme-provider";

/** matchMedia stub whose "dark" answer can be flipped, firing change listeners. */
function stubSystem(prefersDark: boolean) {
  const listeners = new Set<() => void>();
  const state = { dark: prefersDark };
  vi.stubGlobal(
    "matchMedia",
    vi.fn((query: string) => ({
      get matches() {
        return query.includes("dark") ? state.dark : !state.dark;
      },
      media: query,
      addEventListener: (_: string, l: () => void) => listeners.add(l),
      removeEventListener: (_: string, l: () => void) => listeners.delete(l),
    })),
  );
  return {
    set(dark: boolean) {
      state.dark = dark;
      listeners.forEach((l) => l());
    },
  };
}

function resetDom() {
  const html = document.documentElement;
  html.setAttribute("data-theme", "dark");
  html.style.colorScheme = "";
  document.head.innerHTML = '<meta name="theme-color" content="#000000">';
  localStorage.clear();
}

beforeEach(resetDom);
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("theme core", () => {
  it("preserves text without embedding HTML delimiters in the inline script", () => {
    const value = 'a "quoted" </script> marker';
    const encoded = scriptString(value);
    expect(encoded).not.toContain("<");
    expect(JSON.parse(encoded)).toBe(value);
  });

  it("defaults to dark and ignores unknown stored values", () => {
    expect(DEFAULT_PREFERENCE).toBe("dark");
    expect(parsePreference(null)).toBe("dark");
    expect(parsePreference("sepia")).toBe("dark");
    expect(parsePreference("light")).toBe("light");
    expect(parsePreference("system")).toBe("system");
  });

  it("resolves system against the OS setting", () => {
    expect(resolveTheme("system", true)).toBe("dark");
    expect(resolveTheme("system", false)).toBe("light");
    expect(resolveTheme("light", true)).toBe("light");
    expect(resolveTheme("dark", false)).toBe("dark");
  });

  it("reads and writes the stored preference, surviving blocked storage", () => {
    expect(readPreference(localStorage)).toBe("dark");
    expect(writePreference(localStorage, "light")).toBe(true);
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("light");
    expect(readPreference(localStorage)).toBe("light");

    const blocked = {
      getItem: () => {
        throw new Error("SecurityError");
      },
      setItem: () => {
        throw new Error("QuotaExceededError");
      },
      removeItem: () => undefined,
    };
    expect(readPreference(blocked)).toBe("dark");
    expect(writePreference(blocked, "light")).toBe(false);
    expect(readPreference(null)).toBe("dark");
  });

  it("applies the attribute, color-scheme and browser chrome colour", () => {
    applyTheme(document.documentElement, "light");
    expect(document.documentElement.getAttribute("data-theme")).toBe("light");
    expect(document.documentElement.style.colorScheme).toBe("light");
    expect(document.querySelector('meta[name="theme-color"]')?.getAttribute("content")).toBe(THEME_COLOR.light);
  });
});

describe("pre-paint script", () => {
  const run = () => new Function(THEME_SCRIPT)();

  it("keeps dark when nothing is stored", () => {
    stubSystem(false);
    document.documentElement.setAttribute("data-theme", "light");
    run();
    expect(document.documentElement.getAttribute("data-theme")).toBe("dark");
  });

  it("applies a stored light choice before paint", () => {
    localStorage.setItem(THEME_STORAGE_KEY, "light");
    run();
    expect(document.documentElement.getAttribute("data-theme")).toBe("light");
    expect(document.documentElement.style.colorScheme).toBe("light");
    expect(document.querySelector('meta[name="theme-color"]')?.getAttribute("content")).toBe(THEME_COLOR.light);
  });

  it("follows the OS for system, and agrees with resolveTheme", () => {
    localStorage.setItem(THEME_STORAGE_KEY, "system");
    for (const dark of [true, false]) {
      stubSystem(dark);
      run();
      expect(document.documentElement.getAttribute("data-theme")).toBe(resolveTheme("system", dark));
    }
  });

  it("falls back to dark on a garbage value", () => {
    localStorage.setItem(THEME_STORAGE_KEY, "{bad");
    document.documentElement.setAttribute("data-theme", "light");
    run();
    expect(document.documentElement.getAttribute("data-theme")).toBe("dark");
  });
});

function Probe() {
  const { theme, preference, setPreference } = useTheme();
  return (
    <div>
      <p data-testid="state">
        {theme}/{preference ?? "unknown"}
      </p>
      <button onClick={() => setPreference("light")}>light</button>
      <button onClick={() => setPreference("system")}>system</button>
      <button onClick={() => setPreference("dark")}>dark</button>
    </div>
  );
}

describe("<ThemeProvider>", () => {
  it("applies the stored preference to <html> and stores new choices", () => {
    stubSystem(true);
    localStorage.setItem(THEME_STORAGE_KEY, "light");
    render(
      <ThemeProvider>
        <Probe />
      </ThemeProvider>,
    );
    expect(screen.getByTestId("state").textContent).toBe("light/light");
    expect(document.documentElement.getAttribute("data-theme")).toBe("light");

    act(() => screen.getByText("dark").click());
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("dark");
    expect(document.documentElement.getAttribute("data-theme")).toBe("dark");
  });

  it("tracks the OS while the preference is system", () => {
    const system = stubSystem(true);
    render(
      <ThemeProvider>
        <Probe />
      </ThemeProvider>,
    );
    act(() => screen.getByText("system").click());
    expect(screen.getByTestId("state").textContent).toBe("dark/system");
    act(() => system.set(false));
    expect(screen.getByTestId("state").textContent).toBe("light/system");
    expect(document.documentElement.getAttribute("data-theme")).toBe("light");
  });

  it("follows a change made in another tab", () => {
    stubSystem(true);
    render(
      <ThemeProvider>
        <Probe />
      </ThemeProvider>,
    );
    expect(screen.getByTestId("state").textContent).toBe("dark/dark");
    act(() => {
      localStorage.setItem(THEME_STORAGE_KEY, "light");
      window.dispatchEvent(new StorageEvent("storage", { key: THEME_STORAGE_KEY, newValue: "light" }));
    });
    expect(document.documentElement.getAttribute("data-theme")).toBe("light");
  });

  it("reports dark outside the provider", () => {
    render(<Probe />);
    expect(screen.getByTestId("state").textContent).toBe("dark/unknown");
  });
});
