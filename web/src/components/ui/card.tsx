// Panel (alias Card): the card every screen is built from (affectUI clean card): a surface a step
// lighter than the ground, a quiet 1px edge, 10px radius and a soft lift.
//
//   <Panel>
//     <PanelHeader><PanelTitle>Recent handoffs</PanelTitle><Button size="sm">View all</Button></PanelHeader>
//     <PanelBody>...</PanelBody>
//   </Panel>
//
// `interactive` adds a hover lift for cards that are links; `selected` a lime-washed edge.
import type { ComponentProps } from "react";

import { cn } from "@/lib/utils";

export function Panel({
  className,
  interactive = false,
  selected = false,
  ...props
}: ComponentProps<"section"> & { interactive?: boolean; selected?: boolean }) {
  return (
    <section
      data-slot="panel"
      data-selected={selected || undefined}
      className={cn(
        "rounded-lg border border-rule bg-surface text-foreground shadow-sm",
        interactive &&
          "transition-[border-color,box-shadow,background-color] duration-[var(--duration-base)] hover:border-rule-strong hover:shadow-md",
        selected && "border-primary/50 bg-selected",
        className,
      )}
      {...props}
    />
  );
}

export function PanelHeader({ className, ...props }: ComponentProps<"div">) {
  return (
    <div
      data-slot="panel-header"
      className={cn("flex min-h-12 flex-wrap items-center justify-between gap-3 border-b border-rule px-4 py-2.5", className)}
      {...props}
    />
  );
}

/** The panel's name: Instrument Sans semibold at section size. Keep it short. */
export function PanelTitle({ className, ...props }: ComponentProps<"h2">) {
  return <h2 data-slot="panel-title" className={cn("font-display text-section", className)} {...props} />;
}

export function PanelDescription({ className, ...props }: ComponentProps<"p">) {
  return <p className={cn("text-small text-muted-foreground", className)} {...props} />;
}

export function PanelBody({ className, ...props }: ComponentProps<"div">) {
  return <div data-slot="panel-body" className={cn("p-4", className)} {...props} />;
}

export function PanelFooter({ className, ...props }: ComponentProps<"div">) {
  return (
    <div
      data-slot="panel-footer"
      className={cn("flex items-center justify-end gap-2 border-t border-rule px-4 py-3", className)}
      {...props}
    />
  );
}

export const Card = Panel;
export const CardHeader = PanelHeader;
export const CardTitle = PanelTitle;
export const CardDescription = PanelDescription;
export const CardContent = PanelBody;
export const CardFooter = PanelFooter;
