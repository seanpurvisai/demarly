"use client";
// Adapted from shadcn/ui "base-nova" (MIT) via the Demarly v1 frontend; restyled after affectUI's
// clean dialog (MIT): an overlay card with a 16px radius and a soft lift on a dimmed backdrop.
//
//   <Dialog>
//     <DialogTrigger render={<Button />}>Add a source</DialogTrigger>
//     <DialogContent>
//       <DialogHeader><DialogTitle>Add a source</DialogTitle><DialogDescription>...</DialogDescription></DialogHeader>
//       ...body...
//       <DialogFooter><DialogClose render={<Button />}>Cancel</DialogClose><Button variant="primary">Add</Button></DialogFooter>
//     </DialogContent>
//   </Dialog>
import { Dialog as DialogPrimitive } from "@base-ui/react/dialog";
import { X } from "lucide-react";
import type { ComponentProps } from "react";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

export const Dialog = DialogPrimitive.Root;
export const DialogTrigger = DialogPrimitive.Trigger;
export const DialogClose = DialogPrimitive.Close;
export const DialogPortal = DialogPrimitive.Portal;

/** Shared by Dialog, Sheet and ConfirmDialog. */
export const backdropClass =
  "fixed inset-0 z-50 bg-scrim transition-opacity duration-[var(--duration-slow)] ease-out data-ending-style:opacity-0 data-starting-style:opacity-0";

/** The dialog card, shared with ConfirmDialog. */
export const dialogPopupClass = cn(
  "fixed top-1/2 left-1/2 z-50 flex max-h-[calc(100dvh-2rem)] w-[calc(100%-2rem)] -translate-x-1/2 -translate-y-1/2 flex-col gap-4 overflow-y-auto",
  "rounded-2xl border border-rule-strong bg-overlay p-6 text-foreground shadow-xl outline-none",
  "transition-[opacity,scale] duration-[var(--duration-slow)] ease-out data-ending-style:scale-[0.97] data-ending-style:opacity-0 data-starting-style:scale-[0.97] data-starting-style:opacity-0",
);

export function DialogBackdrop({ className, ...props }: DialogPrimitive.Backdrop.Props) {
  return <DialogPrimitive.Backdrop data-slot="dialog-backdrop" className={cn(backdropClass, className)} {...props} />;
}

export function DialogContent({
  className,
  children,
  showClose = true,
  size = "md",
  ...props
}: DialogPrimitive.Popup.Props & { showClose?: boolean; size?: "sm" | "md" | "lg" }) {
  return (
    <DialogPortal>
      <DialogBackdrop />
      <DialogPrimitive.Popup
        data-slot="dialog-content"
        className={cn(
          dialogPopupClass,
          size === "sm" && "max-w-sm",
          size === "md" && "max-w-lg",
          size === "lg" && "max-w-3xl",
          className,
        )}
        {...props}
      >
        {children}
        {showClose ? (
          <DialogPrimitive.Close
            render={<Button variant="ghost" size="icon-sm" className="absolute top-4 right-4" />}
            aria-label="Close"
          >
            <X aria-hidden="true" />
          </DialogPrimitive.Close>
        ) : null}
      </DialogPrimitive.Popup>
    </DialogPortal>
  );
}

export function DialogHeader({ className, ...props }: ComponentProps<"div">) {
  return <div data-slot="dialog-header" className={cn("flex flex-col gap-1.5 pr-8", className)} {...props} />;
}

export function DialogFooter({ className, ...props }: ComponentProps<"div">) {
  return (
    <div
      data-slot="dialog-footer"
      className={cn("mt-2 flex flex-col-reverse gap-2 sm:flex-row sm:items-center sm:justify-end", className)}
      {...props}
    />
  );
}

export function DialogTitle({ className, ...props }: DialogPrimitive.Title.Props) {
  return (
    <DialogPrimitive.Title
      data-slot="dialog-title"
      className={cn("font-display text-section text-foreground", className)}
      {...props}
    />
  );
}

export function DialogDescription({ className, ...props }: DialogPrimitive.Description.Props) {
  return (
    <DialogPrimitive.Description
      data-slot="dialog-description"
      className={cn("text-small text-muted-foreground", className)}
      {...props}
    />
  );
}
