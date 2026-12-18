import type { ComponentProps } from "react";

import { cn } from "@/lib/utils";

/**
 * Standard page body inside the shell: consistent gutters and a readable max width.
 * `width="full"` for canvases (agent map) and master/detail layouts.
 */
export function Page({ className, width = "default", ...props }: ComponentProps<"div"> & { width?: "default" | "narrow" | "full" }) {
  return (
    <div
      data-slot="page"
      className={cn(
        "w-full px-4 py-6 md:px-8 md:py-8",
        width === "default" && "mx-auto max-w-[1200px]",
        width === "narrow" && "mx-auto max-w-[760px]",
        className,
      )}
      {...props}
    />
  );
}

export function Separator({ className, ...props }: ComponentProps<"hr">) {
  return <hr className={cn("border-0 border-t border-rule", className)} {...props} />;
}
