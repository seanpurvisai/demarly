"use client";

import { useCallback, useEffect, useRef, useState } from "react";

const OVERLAYS = '[role="dialog"],[role="alertdialog"],[role="menu"]';

/** Everything the panel covers, up to the body. Body children stay live: overlays are portaled there. */
function coveredBy(panel: HTMLElement): Element[] {
  const covered: Element[] = [];
  for (let el = panel; el.parentElement && el.parentElement !== document.body; el = el.parentElement) {
    for (const sibling of el.parentElement.children) {
      if (sibling !== el && !sibling.hasAttribute("inert")) covered.push(sibling);
    }
  }
  return covered;
}

/**
 * Focus mode for a panel that fills the viewport itself. The panel stays mounted, so drafts, uploads
 * and the live stream carry on. The document (not the panel) goes native full screen, which keeps
 * sheets, menus and toasts under <body> visible. Without native support the panel still fills the window.
 */
export function useFullscreen<T extends HTMLElement>() {
  const [fullscreen, setFullscreen] = useState(false);
  const panel = useRef<T>(null);
  const active = useRef(false);
  const ownsNative = useRef(false);

  const release = useCallback(() => {
    active.current = false;
    if (ownsNative.current && document.fullscreenElement === document.documentElement) {
      void document.exitFullscreen().catch(() => {});
    }
    ownsNative.current = false;
  }, []);

  const toggle = useCallback(() => {
    if (fullscreen) {
      release();
      setFullscreen(false);
      return;
    }
    active.current = true;
    setFullscreen(true);
    if (!document.fullscreenEnabled || !document.documentElement.requestFullscreen || document.fullscreenElement) return;
    document.documentElement.requestFullscreen().then(
      () => {
        ownsNative.current = true;
        // Closed before the browser finished switching.
        if (!active.current) release();
      },
      () => {},
    );
  }, [fullscreen, release]);

  useEffect(() => {
    if (!fullscreen) return;
    const covered = panel.current ? coveredBy(panel.current) : [];
    covered.forEach((el) => el.setAttribute("inert", ""));

    const onChange = () => {
      if (ownsNative.current && !document.fullscreenElement) setFullscreen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || e.defaultPrevented || e.isComposing) return;
      if (document.querySelector(OVERLAYS)) return;
      setFullscreen(false);
    };
    document.addEventListener("fullscreenchange", onChange);
    window.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("fullscreenchange", onChange);
      window.removeEventListener("keydown", onKey);
      covered.forEach((el) => el.removeAttribute("inert"));
      release();
    };
  }, [fullscreen, release]);

  return { fullscreen, toggle, panel };
}
