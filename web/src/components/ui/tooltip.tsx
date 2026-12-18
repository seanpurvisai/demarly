"use client";
// A small dark label (affectUI clean tooltip). Short hints for icon-only buttons and truncated text. Never put the only copy of important
// information in a tooltip (touch users cannot hover).
//
//   <Tooltip content="Copy id"><Button variant="ghost" size="icon" aria-label="Copy id"><Copy /></Button></Tooltip>
import { Tooltip as TooltipPrimitive } from "@base-ui/react/tooltip";
import type { ReactElement, ReactNode } from "react";

import { cn } from "@/lib/utils";

export const TooltipProvider = TooltipPrimitive.Provider;

export function Tooltip({
  content,
  children,
  side = "top",
  className,
  delay = 400,
}: {
  content: ReactNode;
  /** A single element that accepts ref and props (Button, a, span with tabIndex). */
  children: ReactElement;
  side?: "top" | "bottom" | "left" | "right";
  className?: string;
  delay?: number;
}) {
  return (
    <TooltipPrimitive.Root>
      <TooltipPrimitive.Trigger delay={delay} render={children} />
      <TooltipPrimitive.Portal>
        <TooltipPrimitive.Positioner side={side} sideOffset={6} className="z-50">
          <TooltipPrimitive.Popup
            className={cn(
              "popup-motion max-w-72 rounded-sm bg-tooltip px-2 py-1 text-caption font-medium text-tooltip-foreground shadow-md",
              "data-instant:transition-none",
              className,
            )}
          >
            {content}
          </TooltipPrimitive.Popup>
        </TooltipPrimitive.Positioner>
      </TooltipPrimitive.Portal>
    </TooltipPrimitive.Root>
  );
}
