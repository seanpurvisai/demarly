import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { useFullscreen } from "./use-fullscreen";

function Page() {
  const { fullscreen, toggle, panel } = useFullscreen<HTMLDivElement>();
  return (
    <>
      <nav data-testid="nav" />
      <main>
        <div ref={panel}>
          <button onClick={toggle}>{fullscreen ? "Exit" : "Enter"}</button>
        </div>
      </main>
    </>
  );
}

const root = document.documentElement;
let native: Element | null = null;

function supportNative() {
  Object.defineProperty(document, "fullscreenEnabled", { configurable: true, value: true });
  Object.defineProperty(document, "fullscreenElement", { configurable: true, get: () => native });
  document.exitFullscreen = vi.fn(async () => {
    native = null;
    document.dispatchEvent(new Event("fullscreenchange"));
  });
}

afterEach(() => {
  cleanup();
  native = null;
  for (const key of ["fullscreenEnabled", "fullscreenElement", "exitFullscreen"]) Reflect.deleteProperty(document, key);
  Reflect.deleteProperty(root, "requestFullscreen");
});

describe("full screen", () => {
  it("takes the covered page out of the tab order and gives it back", () => {
    render(<Page />);
    const nav = screen.getByTestId("nav");
    fireEvent.click(screen.getByText("Enter"));
    expect(nav.hasAttribute("inert")).toBe(true);
    expect(screen.getByText("Exit").closest("[inert]")).toBeNull();
    fireEvent.click(screen.getByText("Exit"));
    expect(nav.hasAttribute("inert")).toBe(false);
  });

  it("closes on Escape unless a dialog or another handler has it", () => {
    render(<Page />);
    fireEvent.click(screen.getByText("Enter"));
    const handled = new KeyboardEvent("keydown", { key: "Escape", cancelable: true });
    handled.preventDefault();
    act(() => void window.dispatchEvent(handled));
    expect(screen.queryByText("Exit")).toBeTruthy();
    const dialog = document.createElement("div");
    dialog.setAttribute("role", "dialog");
    document.body.append(dialog);
    fireEvent.keyDown(window, { key: "Escape" });
    dialog.remove();
    expect(screen.queryByText("Exit")).toBeTruthy();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByText("Enter")).toBeTruthy();
  });

  it("follows the browser out of native full screen", async () => {
    supportNative();
    root.requestFullscreen = vi.fn(async () => void (native = root));
    render(<Page />);
    await act(async () => fireEvent.click(screen.getByText("Enter")));
    await act(async () => document.exitFullscreen());
    expect(screen.queryByText("Enter")).toBeTruthy();
  });

  it("leaves native full screen when the panel closed before the browser switched", async () => {
    supportNative();
    let enter = () => {};
    root.requestFullscreen = vi.fn(() => new Promise<void>((resolve) => {
      enter = () => { native = root; resolve(); };
    }));
    render(<Page />);
    fireEvent.click(screen.getByText("Enter"));
    fireEvent.click(screen.getByText("Exit"));
    await act(async () => enter());
    expect(native).toBeNull();
  });
});
