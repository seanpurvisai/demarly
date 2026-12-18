import { CircleAlert, CircleCheck, Info, TriangleAlert } from "lucide-react";
import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

export type NoticeTone = "neutral" | "success" | "attention" | "danger";

const TONE: Record<NoticeTone, { glyph: typeof Info; glyphText: string; box: string }> = {
  neutral: { glyph: Info, glyphText: "text-muted-foreground", box: "border-rule bg-surface" },
  success: { glyph: CircleCheck, glyphText: "text-success", box: "border-success/25 bg-success-soft" },
  attention: { glyph: TriangleAlert, glyphText: "text-attention", box: "border-attention/30 bg-attention-soft" },
  danger: { glyph: CircleAlert, glyphText: "text-danger", box: "border-danger/30 bg-danger-soft" },
};

/**
 * Inline notice: a soft tinted card with glyph, a sentence-case title, optional body and one
 * action. Use for page-level states (API unreachable, a failed load, a warning before a risky
 * form). For transient confirmations use `useToast()` instead.
 */
export function Notice({
  tone = "neutral",
  title,
  children,
  action,
  className,
  live = false,
}: {
  tone?: NoticeTone;
  title: ReactNode;
  children?: ReactNode;
  action?: ReactNode;
  className?: string;
  /** Announce to screen readers when it appears (role="status", or "alert" for danger). */
  live?: boolean;
}) {
  const t = TONE[tone];
  const Glyph = t.glyph;
  return (
    <div
      role={live ? (tone === "danger" ? "alert" : "status") : undefined}
      data-tone={tone}
      className={cn("flex flex-wrap items-start gap-x-3 gap-y-2 rounded-lg border px-4 py-3 sm:flex-nowrap", t.box, className)}
    >
      <Glyph className={cn("mt-0.5 size-4 shrink-0", t.glyphText)} aria-hidden="true" />
      <div className="min-w-0 flex-1">
        <p className="text-small font-medium text-foreground">{title}</p>
        {children ? <div className="mt-0.5 text-small text-muted-foreground">{children}</div> : null}
      </div>
      {action ? <div className="ml-7 shrink-0 sm:ml-0 sm:-my-0.5">{action}</div> : null}
    </div>
  );
}
