"use client";
// Adapted from shadcn/ui "base-nova" (MIT) via the Demarly v1 frontend; restyled.
// A side panel (details, handoff receipts, the mobile nav). Built on the Base UI dialog.
//
//   <Sheet open={!!selected} onOpenChange={(o) => !o && setSelected(null)}>
//     <SheetContent side="right">
//       <SheetHeader><SheetTitle>Claude Code</SheetTitle></SheetHeader>
//       <SheetBody>...</SheetBody>
//     </SheetContent>
//   </Sheet>
import { Dialog as SheetPrimitive } from "@base-ui/react/dialog";
import { X } from "lucide-react";
import type { ComponentProps } from "react";

import { Button } from "@/components/ui/button";
import { backdropClass } from "@/components/ui/dialog";
import { cn } from "@/lib/utils";

export const Sheet = SheetPrimitive.Root;
export const SheetTrigger = SheetPrimitive.Trigger;
export const SheetClose = SheetPrimitive.Close;

export function SheetContent({
  className,
  children,
  side = "right",
  showClose = true,
  ...props
}: SheetPrimitive.Popup.Props & { side?: "left" | "right"; showClose?: boolean }) {
  return (
    <SheetPrimitive.Portal>
      <SheetPrimitive.Backdrop className={backdropClass} />
      <SheetPrimitive.Popup
        data-slot="sheet-content"
        data-side={side}
        className={cn(
          "fixed inset-y-0 z-50 flex h-dvh w-[min(28rem,100%)] flex-col bg-overlay text-foreground shadow-xl outline-none",
          "transition-[translate,opacity] duration-[var(--duration-slow)] ease-out data-ending-style:opacity-0 data-starting-style:opacity-0",
          side === "right" &&
            "right-0 border-l border-rule-strong data-ending-style:translate-x-8 data-starting-style:translate-x-8",
          side === "left" &&
            "left-0 border-r border-rule-strong data-ending-style:-translate-x-8 data-starting-style:-translate-x-8",
          className,
        )}
        {...props}
      >
        {children}
        {showClose ? (
          <SheetPrimitive.Close
            render={<Button variant="ghost" size="icon-sm" className="absolute top-3.5 right-3.5" />}
            aria-label="Close"
          >
            <X aria-hidden="true" />
          </SheetPrimitive.Close>
        ) : null}
      </SheetPrimitive.Popup>
    </SheetPrimitive.Portal>
  );
}

export function SheetHeader({ className, ...props }: ComponentProps<"div">) {
  return <div className={cn("flex flex-col gap-1 border-b border-rule px-5 py-4 pr-14", className)} {...props} />;
}

export function SheetBody({ className, ...props }: ComponentProps<"div">) {
  return <div className={cn("flex-1 overflow-y-auto px-5 py-4", className)} {...props} />;
}

export function SheetFooter({ className, ...props }: ComponentProps<"div">) {
  return (
    <div className={cn("flex items-center justify-end gap-2 border-t border-rule px-5 py-3", className)} {...props} />
  );
}

export function SheetTitle({ className, ...props }: SheetPrimitive.Title.Props) {
  return <SheetPrimitive.Title className={cn("font-display text-section", className)} {...props} />;
}

export function SheetDescription({ className, ...props }: SheetPrimitive.Description.Props) {
  return <SheetPrimitive.Description className={cn("text-small text-muted-foreground", className)} {...props} />;
}
