"use client";
// A small floating card attached to its trigger (affectUI clean popover look, Base UI behaviour).
// For a read-only preview on hover use HoverCard; for actions use DropdownMenu.
//
//   <Popover>
//     <PopoverTrigger render={<Button />}>Details</PopoverTrigger>
//     <PopoverContent title="Claude Code" description="Mailbox on vps-2">...</PopoverContent>
//   </Popover>
import { Popover as PopoverPrimitive } from "@base-ui/react/popover";
import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

export const Popover = PopoverPrimitive.Root;
export const PopoverTrigger = PopoverPrimitive.Trigger;
export const PopoverClose = PopoverPrimitive.Close;

export function PopoverContent({
  className,
  children,
  title,
  description,
  side = "bottom",
  align = "center",
  sideOffset = 8,
  ...props
}: PopoverPrimitive.Popup.Props &
  Pick<PopoverPrimitive.Positioner.Props, "side" | "align" | "sideOffset"> & {
    title?: ReactNode;
    description?: ReactNode;
  }) {
  return (
    <PopoverPrimitive.Portal>
      <PopoverPrimitive.Positioner side={side} align={align} sideOffset={sideOffset} className="z-50 outline-none">
        <PopoverPrimitive.Popup
          data-slot="popover-content"
          className={cn(
            "popup-motion flex w-72 max-w-[calc(100vw-2rem)] flex-col gap-2 rounded-lg border border-rule-strong bg-overlay p-3 text-small text-foreground shadow-lg outline-none",
            className,
          )}
          {...props}
        >
          {title ? <PopoverPrimitive.Title className="text-small font-semibold">{title}</PopoverPrimitive.Title> : null}
          {description ? (
            <PopoverPrimitive.Description className="text-small text-muted-foreground">{description}</PopoverPrimitive.Description>
          ) : null}
          {children}
        </PopoverPrimitive.Popup>
      </PopoverPrimitive.Positioner>
    </PopoverPrimitive.Portal>
  );
}
