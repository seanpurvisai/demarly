"use client";
// Underline tabs: the selected tab gets foreground text and a 2px lime line that glides to it.
// For a compact switch between a few views (filters, Board / List) use SegmentedControl instead.
//
//   <Tabs defaultValue="page">
//     <TabsList><TabsTab value="page">Page</TabsTab><TabsTab value="records">Records</TabsTab></TabsList>
//     <TabsPanel value="page">...</TabsPanel>
//   </Tabs>
import { Tabs as TabsPrimitive } from "@base-ui/react/tabs";

import { cn } from "@/lib/utils";

export function Tabs({ className, ...props }: TabsPrimitive.Root.Props) {
  return <TabsPrimitive.Root data-slot="tabs" className={cn("flex flex-col", className)} {...props} />;
}

export function TabsList({ className, children, ...props }: TabsPrimitive.List.Props) {
  return (
    <TabsPrimitive.List
      data-slot="tabs-list"
      className={cn("relative z-0 flex items-end gap-5 overflow-x-auto overflow-y-hidden border-b border-rule", className)}
      {...props}
    >
      {children}
      <TabsPrimitive.Indicator
        aria-hidden="true"
        className={cn(
          "absolute bottom-0 left-0 h-0.5 w-(--active-tab-width) translate-x-(--active-tab-left) rounded-full bg-primary",
          "transition-[translate,width] duration-[var(--duration-base)] ease-out",
        )}
      />
    </TabsPrimitive.List>
  );
}

export function TabsTab({ className, ...props }: TabsPrimitive.Tab.Props) {
  return (
    <TabsPrimitive.Tab
      data-slot="tabs-tab"
      className={cn(
        "inline-flex h-9 shrink-0 items-center gap-1.5 rounded-t-sm px-0.5 text-small font-medium whitespace-nowrap text-muted-foreground transition-colors",
        "hover:text-foreground focus-visible:outline-offset-[-2px] data-active:text-foreground",
        "data-disabled:cursor-not-allowed data-disabled:opacity-50 data-disabled:hover:text-muted-foreground",
        "[&_svg]:size-4 [&_svg]:text-subtle-foreground data-active:[&_svg]:text-accent",
        className,
      )}
      {...props}
    />
  );
}

/** Alias for people used to shadcn naming. */
export const TabsTrigger = TabsTab;

export function TabsPanel({ className, ...props }: TabsPrimitive.Panel.Props) {
  return <TabsPrimitive.Panel data-slot="tabs-panel" className={cn("pt-4 outline-none", className)} {...props} />;
}

export const TabsContent = TabsPanel;
