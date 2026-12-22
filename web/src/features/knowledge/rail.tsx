"use client";
// The knowledge explorer: add sources, search records, the page tree and the other knowledge views.
import { FilePlus2, Search, X, type LucideIcon } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useMemo, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { List, ListRow } from "@/components/ui/list";
import { Notice } from "@/components/ui/notice";
import { SkeletonRows } from "@/components/ui/skeleton";
import { StatusPill } from "@/components/ui/status-pill";
import { Working } from "@/components/ui/working";
import { formatCount } from "@/lib/format";

import { pageHref } from "./api";
import { CitationTag } from "./citation-tag";
import { describeKbError } from "./errors";
import { useKbSearch, usePendingProposalCount, useSources, useTree } from "./hooks";
import { NewPageDialog } from "./new-page-dialog";
import { PageTree } from "./page-tree";
import { PasteTextDialog } from "./paste-dialog";
import { ancestorIds, buildTree } from "./tree";
import type { Source } from "./types";
import { UploadPanel } from "./upload-panel";

const RESERVED = new Set(["browse", "search", "proposals", "log"]);

/** The page id in the URL, or null on the overview and the other views. */
export function selectedPageId(pathname: string): string | null {
  const m = /^\/knowledge\/([^/?#]+)/.exec(pathname);
  if (!m || RESERVED.has(m[1])) return null;
  return decodeURIComponent(m[1]);
}

export function Rail({
  tools,
  close,
}: {
  tools: { href: string; icon: LucideIcon; label: string }[];
  close: () => void;
}) {
  const [pasting, setPasting] = useState(false);
  const [pasted, setPasted] = useState<Source[]>([]);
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
    <>
      <header className="kb-explorer-title">
        <h2>Knowledge</h2>
        <Button variant="ghost" size="icon-sm" aria-label="New page" title="New page" onClick={() => setCreating(true)}>
          <FilePlus2 aria-hidden="true" />
        </Button>
        <Button className="kb-close-drawer" variant="ghost" size="icon-sm" aria-label="Close explorer" onClick={close}>
          <X aria-hidden="true" />
        </Button>
      </header>
      <div className="kb-import">
        <UploadPanel onPasteText={() => setPasting(true)} />
        {pasted.length > 0 && <PastedSources sources={pasted} onDismiss={() => setPasted([])} />}
        <div className="relative mt-3">
          <Search
            className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground"
            aria-hidden="true"
          />
          <Input
            type="search"
            role="searchbox"
            aria-label="Search records"
            placeholder="Search all records"
            className="pl-8 text-[13px]"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key !== "Escape" || !query) return;
              e.stopPropagation(); // clear the search first; a second Escape closes the drawer
              setQuery("");
            }}
          />
        </div>
      </div>
      <div className="kb-files">
        {searching ? (
          <SearchResults query={query} />
        ) : (
          <>
            <div className="kb-caption">
              Files <span>{pages?.length}</span>
            </div>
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
      </div>
      <nav aria-label="Knowledge tools" className="kb-tools">
        {tools.map(({ href, label, icon: Icon }) => (
          <Link key={href} href={href} aria-current={pathname === href ? "page" : undefined}>
            <Icon size={15} aria-hidden="true" />
            {label}
            {href === "/knowledge/proposals" && pending > 0 && (
              <Badge variant="attention">
                {pending}
                <span className="sr-only"> waiting</span>
              </Badge>
            )}
          </Link>
        ))}
      </nav>
      <NewPageDialog open={creating} onOpenChange={setCreating} defaultParentId={selectedId} />
      <PasteTextDialog
        open={pasting}
        onOpenChange={setPasting}
        onCreated={(next) => {
          setQuery("");
          setPasted((previous) => [...next, ...previous]);
        }}
      />
    </>
  );
}

/** Text pasted in this session, with its live status, until the user dismisses it. */
function PastedSources({ sources, onDismiss }: { sources: Source[]; onDismiss: () => void }) {
  const { data } = useSources();
  return (
    <section className="kb-pasted" aria-label="Pasted sources" aria-live="polite">
      <ul>
        {sources.map((pasted) => {
          const source = data?.find((s) => s.id === pasted.id) ?? pasted;
          return (
            <li key={source.id}>
              {source.page_id && source.status === "ready" ? (
                <Link href={pageHref(source.page_id)} title={source.title}>
                  {source.title}
                </Link>
              ) : (
                <span title={source.error ?? source.title}>{source.title}</span>
              )}
              <StatusPill status={source.status} variant="plain" />
            </li>
          );
        })}
      </ul>
      <Button variant="ghost" size="sm" onClick={onDismiss}>
        Dismiss
      </Button>
    </section>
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
          <p className="px-3 pt-3 text-caption text-muted-foreground tabular">
            {formatCount(hits.length, "record")} matched
          </p>
          <List aria-label="Search results" className="mt-2 border-t border-rule">
            {hits.map((h) => (
              <ListRow
                key={h.id}
                className="items-start"
                render={<Link href={pageHref(h.page_id, { tab: "records", record: h.citation_id })} />}
              >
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
        <Button
          variant="link"
          render={<Link href={`/knowledge/search?q=${encodeURIComponent(query.trim())}`} />}
          nativeButton={false}
        >
          See scores and how an agent searches
        </Button>
      </div>
    </div>
  );
}
