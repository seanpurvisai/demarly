// List rows for master/detail rails and simple lists where a full <Table> is too much. Rows are
// separated by quiet rules; the selected row gets a lime wash and a 2px lime bar.
//
//   <List aria-label="Sources">
//     {sources.map((s) => (
//       <ListRow key={s.id} selected={s.id === current} render={<Link href={`/knowledge/${s.id}`} />}>
//         <span className="flex-1 truncate">{s.title}</span>
//         <StatusPill status={s.status} variant="plain" />
//       </ListRow>
//     ))}
//   </List>
import { cloneElement, isValidElement, type ComponentProps, type ReactElement, type ReactNode } from "react";

import { cn } from "@/lib/utils";

export function List({ className, ...props }: ComponentProps<"ul">) {
  return <ul data-slot="list" className={cn("flex flex-col", className)} {...props} />;
}

type ListRowProps = {
  selected?: boolean;
  /** Render the row content inside this element (a <Link>, <button>) to make it interactive. */
  render?: ReactElement<{ className?: string; children?: ReactNode; "aria-current"?: string }>;
  className?: string;
  children: ReactNode;
};

export function ListRow({ selected = false, render, className, children }: ListRowProps) {
  const rowClass = cn(
    "flex min-h-10 w-full items-center gap-3 px-3 py-2 text-left text-small text-foreground",
    render && "transition-colors hover:bg-hover focus-visible:outline-offset-[-2px] pointer-coarse:min-h-11",
    selected && "bg-selected font-medium selected-bar hover:bg-selected",
    className,
  );
  return (
    <li data-slot="list-row" data-selected={selected || undefined} className="border-b border-rule last:border-b-0">
      {render && isValidElement(render) ? (
        cloneElement(render, {
          className: cn(rowClass, render.props.className),
          "aria-current": selected ? "true" : undefined,
          children,
        })
      ) : (
        <div className={rowClass}>{children}</div>
      )}
    </li>
  );
}
