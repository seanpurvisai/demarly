// A citation id (SRC-07-P03) as the kit shows it: mono, tabular, lime. Reusable from the Desk UI.
//
//   <CitationTag id="SRC-07-P03" />                          copyable
//   <CitationTag id={hit.citation_id} pageId={hit.page_id} />  links to the record in its page
import Link from "@/lib/workspace";

import { CopyButton } from "@/components/ui/copy-button";
import { IdTag } from "@/components/ui/id-tag";
import { formatPublicId } from "@/lib/format";
import { cn } from "@/lib/utils";

import { pageHref } from "./api";

export function CitationTag({
  id,
  pageId,
  copyable = true,
  tone = "accent",
  className,
}: {
  id: string;
  /** When set, the id links to that page's Records tab at this record. */
  pageId?: string | null;
  copyable?: boolean;
  tone?: "accent" | "muted" | "foreground";
  className?: string;
}) {
  const tag = <IdTag id={id} tone={tone} />;
  return (
    <span className={cn("inline-flex items-center gap-1", className)}>
      {pageId ? (
        <Link href={pageHref(pageId, { tab: "records", record: id })} className="rounded-sm underline-offset-4 hover:underline" aria-label={`Open ${formatPublicId(id)}`}>
          {tag}
        </Link>
      ) : (
        tag
      )}
      {copyable ? <CopyButton value={id} iconOnly label={`Copy ${formatPublicId(id)}`} size="sm" /> : null}
    </span>
  );
}
