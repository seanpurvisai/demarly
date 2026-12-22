// Page title block. The title is the one place besides the wordmark that may use Young Serif
// (`font-brand`); everything else on the page is Instrument Sans. Description in body text,
// actions on the right (at most one `primary` Button per view).
//
//   <PageHeader
//     slug="Knowledge"
//     title="Register"
//     description="Pages every connected agent can read."
//     actions={<Button variant="primary">Add a source</Button>}
//   />
import type { ReactNode } from "react";

import { SectionSlug } from "@/components/ui/section-slug";
import { cn } from "@/lib/utils";

export function PageHeader({
  title,
  description,
  slug,
  actions,
  children,
  ruled = true,
  titleFace = "sans",
  className,
}: {
  title: ReactNode;
  description?: ReactNode;
  /** Small lime label above the title. */
  slug?: ReactNode;
  actions?: ReactNode;
  /** Rendered under the title row (tabs, filters, breadcrumbs). */
  children?: ReactNode;
  /** Kept for compatibility. The new look separates the header by space, not a rule; `ruled`
   *  only adds a little more room below when nothing follows inside the header. */
  ruled?: boolean;
  /** "brand" sets the title in Young Serif. The default is Instrument Sans semibold. */
  titleFace?: "brand" | "sans";
  className?: string;
}) {
  return (
    <header data-slot="page-header" className={cn("mb-6", ruled && !children && "mb-8", className)}>
      <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3">
        <div className="min-w-0 flex-1">
          {slug ? <SectionSlug className="mb-1">{slug}</SectionSlug> : null}
          <h1
            className={cn(
              "text-foreground",
              titleFace === "brand" ? "font-brand text-[1.75rem] leading-9" : "font-display text-[1.75rem] leading-9 tracking-[-0.035em]",
            )}
          >
            {title}
          </h1>
          {description ? <p className="mt-1.5 max-w-[44rem] text-body text-muted-foreground">{description}</p> : null}
        </div>
        {actions ? <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div> : null}
      </div>
      {children ? <div className="mt-5">{children}</div> : null}
    </header>
  );
}
