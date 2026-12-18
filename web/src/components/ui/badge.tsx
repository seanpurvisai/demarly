// Small label for counts, kinds and scopes ("Mailbox", "kb:read", "3 new"), after affectUI's
// clean badge: a soft tinted fill, no outline (except `strong`).
// Not for status: statuses go through <StatusPill> (word + glyph).
import { cva, type VariantProps } from "class-variance-authority";
import type { ComponentProps } from "react";

import { cn } from "@/lib/utils";

export const badgeVariants = cva(
  "inline-flex h-5 shrink-0 items-center gap-1 rounded-xs px-1.5 text-caption font-medium whitespace-nowrap tabular [&_svg]:size-3",
  {
    variants: {
      variant: {
        neutral: "bg-hover text-muted-foreground",
        strong: "border border-rule-strong bg-transparent text-foreground",
        accent: "bg-accent-soft text-accent",
        attention: "bg-attention-soft text-attention",
        danger: "bg-danger-soft text-danger",
        success: "bg-success-soft text-success",
        info: "bg-info-soft text-info",
        /** Solid lime count, e.g. the "Needs you" count. Use once per screen at most. */
        count: "min-w-5 justify-center rounded-full bg-primary px-1.5 text-primary-foreground",
      },
    },
    defaultVariants: { variant: "neutral" },
  },
);

export function Badge({ className, variant, ...props }: ComponentProps<"span"> & VariantProps<typeof badgeVariants>) {
  return <span data-slot="badge" className={cn(badgeVariants({ variant }), className)} {...props} />;
}
