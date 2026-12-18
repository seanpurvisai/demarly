import type { ComponentProps } from "react";

import { cn } from "@/lib/utils";

/**
 * Small lime label above a heading (13px medium, sentence case). The only eyebrow style
 * allowed: never uppercase, never tracked.
 *   <SectionSlug>Knowledge</SectionSlug><h1>Register</h1>
 */
export function SectionSlug({ className, ...props }: ComponentProps<"p">) {
  return <p data-slot="section-slug" className={cn("text-small font-medium text-accent", className)} {...props} />;
}
