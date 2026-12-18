import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

import { ManagedMark } from "./managed-mark";

/**
 * An empty state about agents: the thread node in lime at 72px over a plain ground, a sentence-case
 * title and one honest line. The emblem is decorative here; the words carry the meaning.
 */
export function EmblemEmpty({
  title,
  description,
  action,
  className,
}: {
  title: ReactNode;
  description?: ReactNode;
  action?: ReactNode;
  className?: string;
}) {
  return (
    <div data-slot="emblem-empty" className={cn("flex flex-col items-center px-4 py-6 text-center", className)}>
      {/* 9px of clear space around a 72px emblem is the 12.5% floor; the margin gives more. */}
      <ManagedMark size={72} color="lime" className="mb-4" />
      <h3 className="font-display text-section text-foreground">{title}</h3>
      {description ? <p className="mt-1.5 max-w-sm text-small text-muted-foreground">{description}</p> : null}
      {action ? <div className="mt-5 flex flex-wrap justify-center gap-2">{action}</div> : null}
    </div>
  );
}
