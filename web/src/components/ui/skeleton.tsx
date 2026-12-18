import type { ComponentProps } from "react";

import { cn } from "@/lib/utils";

/** Placeholder block while data loads. Size it like the content it stands for. */
export function Skeleton({ className, ...props }: ComponentProps<"div">) {
  return (
    <div
      data-slot="skeleton"
      aria-hidden="true"
      className={cn("skeleton-pulse rounded-sm bg-hover motion-reduce:animate-none", className)}
      {...props}
    />
  );
}

/** A few skeleton rows, the loading state for lists and tables. */
export function SkeletonRows({ rows = 4, className }: { rows?: number; className?: string }) {
  return (
    <div className={cn("flex flex-col", className)} aria-hidden="true">
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="flex h-10 items-center gap-3 border-b border-rule px-3 last:border-b-0">
          <Skeleton className="h-3 w-1/3" />
          <Skeleton className="ml-auto h-3 w-16" />
        </div>
      ))}
    </div>
  );
}
