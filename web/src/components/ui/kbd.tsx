import type { ComponentProps } from "react";

import { cn } from "@/lib/utils";

/** Keyboard key chip (affectUI clean kbd): <Kbd>Ctrl</Kbd> <Kbd>Enter</Kbd> */
export function Kbd({ className, ...props }: ComponentProps<"kbd">) {
  return (
    <kbd
      data-slot="kbd"
      className={cn(
        "inline-flex h-5 min-w-5 items-center justify-center rounded-xs border border-rule-strong bg-raised px-1 font-sans text-caption leading-none font-medium text-muted-foreground shadow-[inset_0_-1px_0_var(--rule-strong)]",
        className,
      )}
      {...props}
    />
  );
}
