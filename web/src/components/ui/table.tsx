// Adapted from shadcn/ui (MIT) via the Demarly v1 frontend; restyled. Rows are 40px, separated by
// quiet rules; numbers are tabular. A selected row gets a lime wash and the 2px lime bar
// (`selected` prop). Make a whole row clickable by putting a <Link> in the first cell and
// using `interactive`; keep real buttons for row actions in the last cell.
import type { ComponentProps } from "react";

import { cn } from "@/lib/utils";

export function Table({ className, ...props }: ComponentProps<"table">) {
  return (
    <div data-slot="table-container" className="relative w-full overflow-x-auto">
      <table data-slot="table" className={cn("w-full caption-bottom border-collapse text-small tabular", className)} {...props} />
    </div>
  );
}

export function TableHeader({ className, ...props }: ComponentProps<"thead">) {
  return <thead data-slot="table-header" className={cn("border-b border-rule", className)} {...props} />;
}

export function TableBody({ className, ...props }: ComponentProps<"tbody">) {
  return <tbody data-slot="table-body" className={cn("[&_tr:last-child]:border-b-0", className)} {...props} />;
}

export function TableFooter({ className, ...props }: ComponentProps<"tfoot">) {
  return <tfoot className={cn("border-t border-rule font-medium", className)} {...props} />;
}

export function TableRow({
  className,
  selected = false,
  interactive = false,
  ...props
}: ComponentProps<"tr"> & { selected?: boolean; interactive?: boolean }) {
  return (
    <tr
      data-slot="table-row"
      data-selected={selected || undefined}
      aria-selected={selected || undefined}
      className={cn(
        "border-b border-rule",
        interactive && "cursor-pointer transition-colors hover:bg-hover",
        selected && "bg-selected hover:bg-selected [&>td:first-child]:selected-bar [&>td:first-child]:font-medium",
        className,
      )}
      {...props}
    />
  );
}

export function TableHead({ className, ...props }: ComponentProps<"th">) {
  return (
    <th
      data-slot="table-head"
      scope="col"
      className={cn("h-9 px-3 text-left align-middle text-caption font-medium whitespace-nowrap text-subtle-foreground", className)}
      {...props}
    />
  );
}

export function TableCell({ className, ...props }: ComponentProps<"td">) {
  return <td data-slot="table-cell" className={cn("h-10 px-3 align-middle", className)} {...props} />;
}

export function TableCaption({ className, ...props }: ComponentProps<"caption">) {
  return <caption className={cn("mt-3 text-left text-caption text-subtle-foreground", className)} {...props} />;
}
