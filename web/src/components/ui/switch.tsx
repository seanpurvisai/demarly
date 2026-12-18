"use client";

import { Switch as SwitchPrimitive } from "@base-ui/react/switch";

import { cn } from "@/lib/utils";

/**
 * On/off switch for settings that apply immediately (affectUI clean: a pill track, a round
 * thumb that glides). Label it:
 *   <label className="flex items-center gap-3"><Switch /> Allow writes</label>
 * Thumb position and fill both change; pair with words where the state matters.
 */
export function Switch({ className, ...props }: SwitchPrimitive.Root.Props) {
  return (
    <SwitchPrimitive.Root
      data-slot="switch"
      className={cn(
        "relative inline-flex h-5 w-9 shrink-0 items-center rounded-full border border-control bg-surface-muted p-0.5",
        "transition-[background-color,border-color] duration-[var(--duration-base)] ease-out",
        "focus-visible:outline-offset-2 data-checked:border-primary data-checked:bg-primary",
        "data-disabled:cursor-not-allowed data-disabled:opacity-50",
        className,
      )}
      {...props}
    >
      <SwitchPrimitive.Thumb
        className={cn(
          "block size-3.5 rounded-full bg-muted-foreground shadow-xs transition-[translate,background-color] duration-[var(--duration-base)] ease-out",
          "data-checked:translate-x-4 data-checked:bg-primary-foreground",
        )}
      />
    </SwitchPrimitive.Root>
  );
}
