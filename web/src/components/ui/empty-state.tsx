// What a surface says before it has anything to show (affectUI clean empty state: an icon tile,
// a title, one line, one action). Brand voice: name the input, the outcome and the next step.
//
//   <EmptyState
//     icon={<Network />}
//     title="No agents yet"
//     description="Connect your first agent. Work can start at the river and be done up the hill."
//     action={<Button variant="primary" render={<Link href="/agents/new" />} nativeButton={false}>Connect an agent</Button>}
//   />
import type { ReactNode } from "react";

import { SectionSlug } from "@/components/ui/section-slug";
import { cn } from "@/lib/utils";

export function EmptyState({
  title,
  description,
  slug,
  action,
  art,
  icon,
  footnote,
  className,
  size = "page",
  align,
}: {
  title: ReactNode;
  description?: ReactNode;
  slug?: ReactNode;
  /** One action (or a primary + a secondary). Use secondary if the page already has a primary. */
  action?: ReactNode;
  /** Optional artwork (an <img> or <Image>), shown above the text. */
  art?: ReactNode;
  /** A lucide icon (or a product logo) shown in a small tile above the title. */
  icon?: ReactNode;
  /** Small print under the action (e.g. the Systems line). */
  footnote?: ReactNode;
  className?: string;
  /** "page" fills a screen; "inline" sits inside a panel. */
  size?: "page" | "inline";
  /** Centred (default for inline) or start-aligned (default for page). */
  align?: "start" | "center";
}) {
  const centred = (align ?? (size === "inline" ? "center" : "start")) === "center";
  return (
    <div
      data-slot="empty-state"
      className={cn(
        "flex flex-col",
        centred ? "mx-auto items-center text-center" : "items-start",
        size === "page" ? "max-w-[36rem] py-12 md:py-16" : "max-w-[30rem] px-4 py-10",
        className,
      )}
    >
      {art ? <div className="mb-8 w-full max-w-[32rem] overflow-hidden rounded-xl">{art}</div> : null}
      {icon ? (
        <div
          aria-hidden="true"
          className="mb-4 flex size-10 items-center justify-center rounded-md border border-rule-strong bg-raised text-muted-foreground shadow-sm [&_svg]:size-5"
        >
          {icon}
        </div>
      ) : null}
      {slug ? <SectionSlug className="mb-1.5">{slug}</SectionSlug> : null}
      {size === "page" ? (
        <h2 className="font-display text-[1.25rem] leading-7 text-foreground">{title}</h2>
      ) : (
        <h3 className="font-display text-section text-foreground">{title}</h3>
      )}
      {description ? (
        <p className={cn("mt-1.5 text-small text-muted-foreground", size === "page" && "text-body")}>{description}</p>
      ) : null}
      {action ? <div className={cn("mt-5 flex flex-wrap gap-2", centred && "justify-center")}>{action}</div> : null}
      {footnote ? <p className="mt-5 text-caption text-subtle-foreground">{footnote}</p> : null}
    </div>
  );
}
