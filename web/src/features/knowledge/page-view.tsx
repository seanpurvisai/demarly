"use client";
// /knowledge/[pageId]: header with actions, then the tabs Page / Records / Source / Edit.
import { Ellipsis } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useMemo, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { EmptyState } from "@/components/ui/empty-state";
import { IdTag } from "@/components/ui/id-tag";
import { Page as PageFrame } from "@/components/ui/page";
import { PageHeader } from "@/components/ui/page-header";
import { SectionSlug } from "@/components/ui/section-slug";
import { Skeleton, SkeletonRows } from "@/components/ui/skeleton";
import { Tabs, TabsList, TabsPanel, TabsTab } from "@/components/ui/tabs";
import { useToast } from "@/components/ui/toast";
import { isApiError } from "@/lib/api";
import { formatRelative } from "@/lib/format";

import { knowledgeApi, pageHref } from "./api";
import { EditTab } from "./edit-tab";
import { ErrorNotice } from "./error-notice";
import { usePage, useRefreshKnowledge, useSource, useTree } from "./hooks";
import { Markdown } from "./markdown";
import { NewPageDialog } from "./new-page-dialog";
import { MovePageDialog, RenamePageDialog } from "./page-dialogs";
import { KIND_META } from "./page-tree";
import { RecordsTab } from "./records-tab";
import { SourceTab } from "./source-tab";
import type { Page } from "./types";

type TabKey = "page" | "records" | "source" | "edit";

function authorLine(page: Page): string {
  const { type, label } = page.updated_by;
  const who = type === "user" || label.toLowerCase() === type ? label : `${label} (${type})`;
  return `Last edited by ${who}, ${formatRelative(page.updated_at)}`;
}

export function PageView({ pageId }: { pageId: string }) {
  const { data: page, error, isLoading, mutate } = usePage(pageId);

  if (error && !page) {
    if (isApiError(error) && error.status === 404) {
      return (
        <PageFrame>
          <EmptyState
            size="inline"
            className="px-0"
            title="This page is not here"
            description="It may have been deleted, or the link is wrong. Pick a page from the list."
            action={
              <Button render={<Link href="/knowledge" />} nativeButton={false}>
                Back to knowledge
              </Button>
            }
          />
        </PageFrame>
      );
    }
    return (
      <PageFrame>
        <ErrorNotice error={error} onRetry={() => void mutate()} />
      </PageFrame>
    );
  }
  if (isLoading || !page) {
    return (
      <PageFrame>
        <Skeleton className="mb-3 h-4 w-24" />
        <Skeleton className="mb-6 h-9 w-2/3" />
        <SkeletonRows rows={5} />
      </PageFrame>
    );
  }
  // Keyed so switching pages starts the tabs, the editor and the dialogs fresh.
  return <PageDetail key={page.id} page={page} />;
}

function PageDetail({ page }: { page: Page }) {
  const router = useRouter();
  const pathname = usePathname();
  const search = useSearchParams();
  const { toast } = useToast();
  const refresh = useRefreshKnowledge();
  const { data: pages } = useTree();
  const { data: source } = useSource(page.source_id);

  const [renaming, setRenaming] = useState(false);
  const [moving, setMoving] = useState(false);
  const [adding, setAdding] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [dirty, setDirty] = useState(false);
  const onDirty = useCallback((d: boolean) => setDirty(d), []);

  const record = search.get("record");
  const hasSource = page.kind === "source" || page.source_id !== null;
  const requested = search.get("tab");
  const tab: TabKey = useMemo(() => {
    if (requested === "records" || requested === "edit" || requested === "page") return requested;
    if (requested === "source" && hasSource) return "source";
    return record ? "records" : "page";
  }, [requested, hasSource, record]);

  const setTab = (next: TabKey) => {
    if (dirty && tab === "edit" && next !== "edit") {
      toast({ title: "Your edits are kept", description: "Go back to Edit to save them.", tone: "neutral" });
    }
    const params = new URLSearchParams(search.toString());
    params.set("tab", next);
    if (next !== "records") params.delete("record");
    router.replace(`${pathname}?${params.toString()}`, { scroll: false });
  };

  const kind = KIND_META[page.kind] ?? KIND_META.page;
  const slug = source ? <IdTag id={source.citation_prefix} /> : kind.label;

  return (
    <PageFrame>
      <PageHeader
        slug={slug}
        title={page.title}
        description={authorLine(page)}
        ruled={false}
        actions={
          <DropdownMenu>
            <DropdownMenuTrigger render={<Button variant="secondary" aria-label={`Actions for ${page.title}`} />}>
              <Ellipsis aria-hidden="true" />
              Page actions
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuItem onClick={() => setRenaming(true)}>Rename…</DropdownMenuItem>
              <DropdownMenuItem onClick={() => setMoving(true)}>Move under another page…</DropdownMenuItem>
              <DropdownMenuItem onClick={() => setAdding(true)}>Add a page under this one…</DropdownMenuItem>
              <DropdownMenuSeparator />
              <DropdownMenuItem variant="danger" onClick={() => setDeleting(true)}>
                Delete…
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        }
      />

      <Tabs value={tab} onValueChange={(v) => setTab(v as TabKey)}>
        <TabsList aria-label="Page views" className="overflow-y-hidden">
          <TabsTab value="page">Page</TabsTab>
          <TabsTab value="records">
            Records
            <Badge>{page.record_count}</Badge>
          </TabsTab>
          {hasSource ? <TabsTab value="source">Source</TabsTab> : null}
          <TabsTab value="edit">
            Edit
            {dirty ? <Badge variant="attention">Unsaved</Badge> : null}
          </TabsTab>
        </TabsList>

        <TabsPanel value="page" className="pt-6">
          {page.body_md.trim() ? (
            <Markdown source={page.body_md} pages={pages} />
          ) : (
            <p className="max-w-[40rem] text-small text-muted-foreground">
              This page is empty.{" "}
              <button type="button" className="text-accent underline underline-offset-4" onClick={() => setTab("edit")}>
                Write something
              </button>{" "}
              and agents can read it.
            </p>
          )}
          <div className="mt-10 grid max-w-[44rem] gap-6 border-t border-rule pt-5 sm:grid-cols-2">
            <section aria-labelledby="backlinks">
              <SectionSlug>Linked from</SectionSlug>
              <h2 id="backlinks" className="sr-only">
                Backlinks
              </h2>
              {page.backlinks.length ? (
                <ul className="mt-1 flex flex-col gap-1 text-small">
                  {page.backlinks.map((b) => (
                    <li key={b.id}>
                      <Link href={pageHref(b.id)} className="underline underline-offset-4 hover:decoration-2">
                        {b.title}
                      </Link>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="mt-1 text-small text-muted-foreground">No page links here yet. Use [[{page.title}]] in another page.</p>
              )}
            </section>
            <section aria-labelledby="edited">
              <SectionSlug>Last edited</SectionSlug>
              <h2 id="edited" className="sr-only">
                Last edited
              </h2>
              <p className="mt-1 text-small">{authorLine(page).replace("Last edited by ", "")}</p>
            </section>
          </div>
        </TabsPanel>

        <TabsPanel value="records" className="pt-6">
          <RecordsTab pageId={page.id} highlight={record} />
        </TabsPanel>

        {hasSource ? (
          <TabsPanel value="source" className="pt-6">
            <SourceTab sourceId={page.source_id} />
          </TabsPanel>
        ) : null}

        <TabsPanel value="edit" className="pt-6" keepMounted>
          <EditTab page={page} onDirtyChange={onDirty} />
        </TabsPanel>
      </Tabs>

      <RenamePageDialog page={page} open={renaming} onOpenChange={setRenaming} />
      <MovePageDialog page={page} open={moving} onOpenChange={setMoving} />
      <NewPageDialog open={adding} onOpenChange={setAdding} defaultParentId={page.id} />
      <ConfirmDialog
        open={deleting}
        onOpenChange={setDeleting}
        title={`Delete "${page.title}"?`}
        description={
          page.source_id
            ? "This page came from a source. Deleting it also deletes the source, its records and the stored original. This cannot be undone."
            : "Agents can no longer read this page or cite its records. This cannot be undone."
        }
        confirmLabel="Delete page"
        destructive
        onConfirm={async () => {
          if (page.source_id) await knowledgeApi.deleteSource(page.source_id);
          else await knowledgeApi.deletePage(page.id);
          refresh();
          toast({ title: "Page deleted", tone: "success" });
          router.push("/knowledge");
        }}
      />
    </PageFrame>
  );
}
