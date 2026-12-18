"use client";
// Adapted from shadcn/ui "base-nova" (MIT) via the Demarly v1 frontend; restyled after affectUI's
// clean select (MIT): the text field's look for the trigger, an overlay card for the list.
//
//   <Select items={{ daily: "Daily", weekly: "Weekly" }} defaultValue="daily">
//     <SelectTrigger aria-label="Cadence"><SelectValue /></SelectTrigger>
//     <SelectContent>
//       <SelectItem value="daily">Daily</SelectItem>
//       <SelectItem value="weekly">Weekly</SelectItem>
//     </SelectContent>
//   </Select>
//
// Pass `items` (value -> label) so <SelectValue> shows the label rather than the raw value.
import { Select as SelectPrimitive } from "@base-ui/react/select";
import { Check, ChevronsUpDown } from "lucide-react";

import { cn } from "@/lib/utils";

export const Select = SelectPrimitive.Root;

export function SelectValue({ className, ...props }: SelectPrimitive.Value.Props) {
  return (
    <SelectPrimitive.Value
      data-slot="select-value"
      className={cn("flex-1 truncate text-left data-placeholder:text-subtle-foreground", className)}
      {...props}
    />
  );
}

export function SelectTrigger({ className, children, ...props }: SelectPrimitive.Trigger.Props) {
  return (
    <SelectPrimitive.Trigger
      data-slot="select-trigger"
      className={cn(
        "flex h-8 w-full min-w-40 items-center justify-between gap-2 rounded-sm border border-control bg-surface px-2.5 text-small text-foreground shadow-xs select-none pointer-coarse:h-11",
        "transition-[border-color,box-shadow,background-color] hover:border-muted-foreground/70",
        "focus-visible:border-ring focus-visible:outline-3 focus-visible:outline-offset-0 focus-visible:outline-ring/25",
        "data-popup-open:border-ring aria-invalid:border-danger",
        "data-disabled:cursor-not-allowed data-disabled:bg-surface-muted data-disabled:text-subtle-foreground data-disabled:opacity-70",
        className,
      )}
      {...props}
    >
      {children}
      <SelectPrimitive.Icon className="text-subtle-foreground">
        <ChevronsUpDown className="size-3.5" aria-hidden="true" />
      </SelectPrimitive.Icon>
    </SelectPrimitive.Trigger>
  );
}

export function SelectContent({
  className,
  children,
  sideOffset = 6,
  align = "start",
  alignItemWithTrigger = false,
  ...props
}: SelectPrimitive.Popup.Props &
  Pick<SelectPrimitive.Positioner.Props, "align" | "sideOffset" | "side" | "alignItemWithTrigger">) {
  return (
    <SelectPrimitive.Portal>
      <SelectPrimitive.Positioner
        sideOffset={sideOffset}
        align={align}
        alignItemWithTrigger={alignItemWithTrigger}
        className="z-50 outline-none"
      >
        <SelectPrimitive.Popup
          data-slot="select-content"
          className={cn(
            "popup-motion max-h-(--available-height) min-w-(--anchor-width) overflow-y-auto rounded-lg border border-rule-strong bg-overlay p-1 text-small text-foreground shadow-lg outline-none",
            className,
          )}
          {...props}
        >
          <SelectPrimitive.List>{children}</SelectPrimitive.List>
        </SelectPrimitive.Popup>
      </SelectPrimitive.Positioner>
    </SelectPrimitive.Portal>
  );
}

export function SelectItem({ className, children, ...props }: SelectPrimitive.Item.Props) {
  return (
    <SelectPrimitive.Item
      data-slot="select-item"
      className={cn(
        "relative flex h-8 cursor-default items-center gap-2 rounded-sm pr-8 pl-2 outline-none select-none pointer-coarse:h-11",
        "data-highlighted:bg-hover data-selected:font-medium data-disabled:text-subtle-foreground data-disabled:opacity-60",
        className,
      )}
      {...props}
    >
      <SelectPrimitive.ItemText className="flex-1 truncate">{children}</SelectPrimitive.ItemText>
      <SelectPrimitive.ItemIndicator className="absolute right-2 flex text-accent">
        <Check className="size-4" aria-hidden="true" />
      </SelectPrimitive.ItemIndicator>
    </SelectPrimitive.Item>
  );
}

export function SelectGroup(props: SelectPrimitive.Group.Props) {
  return <SelectPrimitive.Group data-slot="select-group" {...props} />;
}

export function SelectLabel({ className, ...props }: SelectPrimitive.GroupLabel.Props) {
  return (
    <SelectPrimitive.GroupLabel
      className={cn("px-2 pt-2 pb-1 text-caption font-medium text-subtle-foreground", className)}
      {...props}
    />
  );
}

export function SelectSeparator({ className, ...props }: SelectPrimitive.Separator.Props) {
  return <SelectPrimitive.Separator className={cn("-mx-1 my-1 h-px bg-rule", className)} {...props} />;
}
