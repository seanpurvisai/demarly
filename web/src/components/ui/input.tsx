import type { ComponentProps } from "react";

import { cn } from "@/lib/utils";

/**
 * Shared look for text-like controls (affectUI clean text field): surface fill, a 1px control
 * border (3:1 against every ground), 6px radius, a soft lime focus ring.
 */
export const controlClass = cn(
  "w-full min-w-0 rounded-sm border border-control bg-surface text-small text-foreground shadow-xs",
  "transition-[border-color,box-shadow,background-color] duration-[var(--duration-fast)]",
  "placeholder:text-subtle-foreground hover:border-muted-foreground/70",
  "focus-visible:border-ring focus-visible:outline-3 focus-visible:outline-offset-0 focus-visible:outline-ring/25",
  "aria-invalid:border-danger aria-invalid:focus-visible:outline-danger/25",
  "disabled:cursor-not-allowed disabled:bg-surface-muted disabled:text-subtle-foreground disabled:opacity-70 disabled:shadow-none",
  "read-only:bg-surface-muted read-only:shadow-none",
);

export function Input({ className, type = "text", ...props }: ComponentProps<"input">) {
  return (
    <input
      type={type}
      data-slot="input"
      className={cn(
        controlClass,
        "h-8 px-2.5 pointer-coarse:h-11",
        "file:mr-3 file:border-0 file:bg-transparent file:font-medium file:text-foreground",
        className,
      )}
      {...props}
    />
  );
}
