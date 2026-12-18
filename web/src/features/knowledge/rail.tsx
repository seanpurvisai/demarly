"use client";
// The knowledge rail: views, search over records, "New page" and the page tree.
import { FileClock, FlaskConical, GitPullRequestArrow, LayoutDashboard, Plus, Search, type LucideIcon } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useMemo, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { List, ListRow } from "@/components/ui/list";
import { Notice } from "@/components/ui/notice";
import { SkeletonRows } from "@/components/ui/skeleton";
import { Working } from "@/components/ui/working";
import { formatCount } from "@/lib/format";

import { pageHref } from "./api";
import { CitationTag } from "./citation-tag";
import { describeKbError } from "./errors";
import { usePendingProposalCount, useKbSearch, useTree } from "./hooks";
import { NewPageDialog } from "./new-page-dialog";
import { PageTree } from "./page-tree";
import { ancestorIds, buildTree } from "./tree";

const VIEWS: { href: string; label: string; icon: LucideIcon; match: (p: string) => boolean }[] = [
  { href: "/knowledge", label: "Overview", icon: LayoutDashboard, match: (p) => p === "/knowledge" },
  { href: "/knowledge/search", label: "Retrieval test", icon: FlaskConical, match: (p) => p.startsWith("/knowledge/search") },
  { href: "/knowledge/proposals", label: "Proposals", icon: GitPullRequestArrow, match: (p) => p.startsWith("/knowledge/proposals") },
  { href: "/knowledge/log", label: "Change log", icon: FileClock, match: (p) => p.startsWith("/knowledge/log") },
];

const RESERVED = new Set(["search", "proposals", "log"]);

/** The page id in the URL, or null on the overview and the other views. */
export function selectedPageId(pathname: string): string | null {
  const m = /^\/knowledge\/([^/?#]+)/.exec(pathname);
  if (!m || RESERVED.has(m[1])) return null;
  return decodeURIComponent(m[1]);
}

export function Rail() {
  const pathname = usePathname() ?? "/knowledge";
  const selectedId = selectedPageId(pathname);
  const { data: pages, error, isLoading, mutate } = useTree();
  const pending = usePendingProposalCount();
  const [query, setQuery] = useState("");
  const [creating, setCreating] = useState(false);

  const roots = useMemo(() => buildTree(pages ?? []), [pages]);
  const ancestors = useMemo(() => (selectedId && pages ? ancestorIds(pages, selectedId) : []), [pages, selectedId]);
  const searching = query.trim().length > 0;

  return (
    <div className="flex flex-col">
      <div className="flex flex-col gap-3 border-b border-rule p-3">
        <div className="flex items-center justify-between gap-2">
          <h2 className="text-small font-semibold text-foreground">Pages</h2>
          <Button size="sm" onClick={() => setCreating(true)}>
            <Plus aria-hidden="true" />
            New page
          </Button>
        </div>
        <div className="relative">
          <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
          <Input
            type="search"
            role="searchbox"
            aria-label="Search records"
            placeholder="Search records"
            className="pl-9"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Escape") setQuery("");
            }}
          />
        </div>
      </div>

      {searching ? (
        <SearchResults query={query} />
      ) : (
        <>
          <nav aria-label="Knowledge views" className="border-b border-rule">
            <List>
              {VIEWS.map((v) => (
                <ListRow key={v.href} selected={v.match(pathname)} render={<Link href={v.href} />}>
                  <v.icon className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                  <span className="flex-1">{v.label}</span>
                  {v.href === "/knowledge/proposals" && pending > 0 ? (
                    <Badge variant="attention">
                      {pending}
                      <span className="sr-only"> waiting</span>
                    </Badge>
                  ) : null}
                </ListRow>
              ))}
            </List>
          </nav>
          {error ? (
            <div className="p-3">
              <Notice
                tone="attention"
                title={describeKbError(error).title}
                action={
                  <Button size="sm" onClick={() => void mutate()}>
                    Retry
                  </Button>
                }
              >
                {describeKbError(error).detail}
              </Notice>
            </div>
          ) : isLoading && !pages ? (
            <SkeletonRows rows={6} className="p-3" />
          ) : roots.length === 0 ? (
            <p className="p-3 text-small text-muted-foreground">No pages yet. Drop a file or add a page.</p>
          ) : (
            <PageTree roots={roots} selectedId={selectedId} ancestors={ancestors} />
          )}
        </>
      )}

      <NewPageDialog open={creating} onOpenChange={setCreating} defaultParentId={selectedId} />
    </div>
  );
}

function SearchResults({ query }: { query: string }) {
  const { data, error, isLoading, pending } = useKbSearch(query, { limit: 10 });
  const hits = data?.hits ?? [];
  return (
    <div aria-live="polite">
      {error ? (
        <div className="p-3">
          <Notice tone="attention" title="Search did not run">
            {describeKbError(error).detail}
          </Notice>
        </div>
      ) : (isLoading && !data) || pending ? (
        <div className="p-3">
          <Working label="Searching" />
        </div>
      ) : hits.length === 0 ? (
        <p className="p-3 text-small text-muted-foreground">No records matched. Try a word that appears in the page.</p>
      ) : (
        <>
          <p className="px-3 pt-3 text-caption text-muted-foreground tabular">{formatCount(hits.length, "record")} matched</p>
          <List aria-label="Search results" className="mt-2 border-t border-rule">
            {hits.map((h) => (
              <ListRow key={h.id} className="items-start" render={<Link href={pageHref(h.page_id, { tab: "records", record: h.citation_id })} />}>
                <span className="flex min-w-0 flex-1 flex-col gap-0.5">
                  <span className="flex items-center gap-2">
                    <CitationTag id={h.citation_id} copyable={false} />
                    <span className="truncate text-caption text-muted-foreground">{h.page_title}</span>
                  </span>
                  <span className="line-clamp-2 text-small font-normal text-foreground">{h.snippet || h.text}</span>
                </span>
              </ListRow>
            ))}
          </List>
        </>
      )}
      <div className="border-t border-rule p-3">
        <Button variant="link" render={<Link href={`/knowledge/search?q=${encodeURIComponent(query.trim())}`} />} nativeButton={false}>
          See scores and how an agent searches
        </Button>
      </div>
    </div>
  );
}
