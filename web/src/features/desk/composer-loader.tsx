// Adapted from BoardUI Composer Loader, MIT License.
// Copyright (c) 2026 Mertcan Dundar Esmergul (BoardUI). See licenses/boardui-MIT.txt.
import { useId } from "react";

import "./desk.css";

/** The SVG sizes itself to the input. No observer or animation runs while idle. */
export function ComposerLoader() {
  const gradient = useId();
  const glow = useId();
  return (
    <svg aria-hidden="true" className="desk-loader pointer-events-none absolute inset-0 size-full rounded-[inherit]">
      <defs>
        <linearGradient id={gradient}>
          <stop stopColor="var(--agent-tone-muse)" />
          <stop offset="0.4" stopColor="var(--agent-tone-gemini)" />
          <stop offset="0.7" stopColor="var(--agent-tone-codex)" />
          <stop offset="1" stopColor="var(--agent-tone, var(--accent))" />
        </linearGradient>
        <filter id={glow} x="-20%" y="-50%" width="140%" height="200%">
          <feGaussianBlur stdDeviation="4" />
        </filter>
      </defs>
      <g stroke={"url(#" + gradient + ")"} fill="none" strokeLinecap="round">
        <rect width="100%" height="100%" rx="18" pathLength={100} strokeWidth={9}
          strokeDasharray="25 75" opacity={0.45} filter={"url(#" + glow + ")"} />
        <rect width="100%" height="100%" rx="18" pathLength={100} strokeWidth={3} strokeDasharray="27 73" />
      </g>
    </svg>
  );
}
