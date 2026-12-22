"use client";

import { ViewportPortal } from "@xyflow/react";
import { Compass, RotateCcw, RotateCw } from "lucide-react";
import { useEffect, useRef, useState, type PointerEvent } from "react";

import { Button } from "@/components/ui/button";
import { Tooltip } from "@/components/ui/tooltip";

import type { Track } from "./spatial-map";

/** A finite motion in response to the controls. No camera work while idle. */
export function useOrbit() {
  const [angle, setAngle] = useState(0);
  const [restingAngle, setRestingAngle] = useState(0);
  const drag = useRef<{ id: number; x: number; start: number } | null>(null);
  const goal = useRef(0);
  const frame = useRef(0);
  const stop = () => cancelAnimationFrame(frame.current);
  useEffect(() => stop, []);
  function rotate(step: number) {
    stop();
    const start = angle;
    const to = step ? goal.current + step * Math.PI / 6 : Math.round(start / (2 * Math.PI)) * 2 * Math.PI;
    goal.current = to;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      setAngle(to);
      setRestingAngle(to);
      return;
    }
    const time = performance.now();
    function tick(now: number) {
      const t = Math.min(1, Math.max(0, (now - time) / 360));
      setAngle(start + (to - start) * t * t * (3 - 2 * t));
      if (t < 1) frame.current = requestAnimationFrame(tick);
      else setRestingAngle(to);
    }
    frame.current = requestAnimationFrame(tick);
  }
  // Leave node drags, touch pan/pinch and Shift-drag to React Flow. A mouse
  // drag on open ground turns the team around its hub, like the Knowledge view.
  function startTurn(e: PointerEvent<HTMLDivElement>) {
    if (e.button || e.shiftKey || e.pointerType === "touch" || !(e.target as Element).classList.contains("react-flow__pane")) return;
    e.preventDefault();
    e.currentTarget.setPointerCapture(e.pointerId);
    stop();
    goal.current = angle;
    drag.current = { id: e.pointerId, x: e.clientX, start: angle };
  }
  function turn(e: PointerEvent<HTMLDivElement>) {
    if (drag.current?.id !== e.pointerId) return;
    const dx = e.clientX - drag.current.x;
    goal.current = drag.current.start - dx * Math.PI / Math.max(320, e.currentTarget.clientWidth * 0.65);
    stop();
    frame.current = requestAnimationFrame(() => setAngle(goal.current));
  }
  function finishTurn(e: PointerEvent<HTMLDivElement>) {
    if (drag.current?.id !== e.pointerId) return;
    drag.current = null;
    stop();
    setAngle(goal.current);
    setRestingAngle(goal.current);
  }
  return {
    angle, rotate, restingAngle,
    events: { onPointerDownCapture: startTurn, onPointerMove: turn, onLostPointerCapture: finishTurn },
  };
}

export function OrbitControls({ angle, rotate }: ReturnType<typeof useOrbit>) {
  return (
    <div role="group" aria-label="Orbit view" className="glass-panel map-orbit-controls">
      {([-1, 0, 1] as const).map((step) => {
        const Icon = step < 0 ? RotateCcw : step > 0 ? RotateCw : Compass;
        const label = step < 0 ? "Rotate left" : step > 0 ? "Rotate right" : "Reset angle";
        return (
          <Tooltip key={step} content={label}>
            <Button variant="ghost" size="icon-sm" aria-label={label} onClick={() => rotate(step)}>
              <Icon size={17} aria-hidden="true" style={!step ? { transform: `rotate(${angle - Math.PI / 4}rad)` } : undefined} />
            </Button>
          </Tooltip>
        );
      })}
    </div>
  );
}

/** The tracks share React Flow's viewport, so they stay put under pan and zoom. */
export function OrbitFloor({ tracks }: { tracks: Track[] }) {
  return (
    <ViewportPortal>
      <svg className="map-tracks" width="1" height="1" aria-hidden="true">
        <g transform="translate(0 5)">
          {tracks.map(({ rx, ry, cy }, i) => (
            <g key={i}>
              <ellipse rx={rx} ry={ry} cy={cy} />
              <ellipse className="map-graduations" rx={rx + 8} ry={ry + 4} cy={cy} />
            </g>
          ))}
        </g>
      </svg>
    </ViewportPortal>
  );
}
