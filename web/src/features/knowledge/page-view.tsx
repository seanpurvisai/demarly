"use client";
// /knowledge/[pageId]: header with actions, then the tabs Page / Records / Source / Edit.
import { Ellipsis, PanelRight } from "lucide-react";
import Link, { usePathname, useRouter, useSample, useSearchParams } from "@/lib/workspace";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { EmptyState } from "@/components/ui/empty-state";
import { IdTag } from "@/components/ui/id-tag";
import { Page as PageFrame } from "@/components/ui/page";
import { PageHeader } from "@/components/ui/page-header";
import { Sheet, SheetContent, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { Skeleton, SkeletonRows } from "@/components/ui/skeleton";
import { Tabs, TabsList, TabsPanel, TabsTab } from "@/components/ui/tabs";
import { useToast } from "@/components/ui/toast";
import { isApiError } from "@/lib/api";
import { formatRelative } from "@/lib/format";

import { pageHref } from "./api";
import { useKnowledgeApi } from "./client";
import { EditTab } from "./edit-tab";
import { ErrorNotice } from "./error-notice";
import { usePage, useRefreshKnowledge, useSource, useTree } from "./hooks";
import { Markdown } from "./markdown";
import { NewPageDialog } from "./new-page-dialog";
import { NotePanel, noteBody } from "./note-panel";
import { MovePageDialog, RenamePageDialog } from "./page-dialogs";
import { KIND_META } from "./page-tree";
import { RecordsTab } from "./records-tab";
import { sectionColors, sectionInk } from "./sections";
import { SourceTab } from "./source-tab";
import { ancestorIds } from "./tree";
import type { Page } from "./types";
import { useWorkspace } from "./workspace-state";

type TabKey = "page" | "records" | "source" | "edit";

function authorLine(page: Page): string {
  const { type, label } = page.updated_by;
  const who = type === "user" || label.toLowerCase() === type ? label : `${label} (${type})`;
  return `Last edited by ${who}, ${formatRelative(page.updated_at)}`;
}

export function PageView({ pageId }: { pageId: string }) {
  const sample = useSample();
  const { data: page, error, isLoading, mutate } = usePage(pageId);

  if (error && !page) {
    if (isApiError(error) && error.status === 404) {
      return (
        <PageFrame>
          <EmptyState
            size="inline"
            className="px-0"
            title="This page is not here"
            description={sample
              ? "Reloading the demo resets pages you create. Choose a page from the explorer."
              : "It may have been deleted, or the link is wrong. Pick a page from the list."}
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
  const knowledgeApi = useKnowledgeApi();
  const router = useRouter();
  const pathname = usePathname();
  const search = useSearchParams();
  const { toast } = useToast();
  const refresh = useRefreshKnowledge();
  const { data: pages } = useTree();
  const { data: source } = useSource(page.source_id);
  const { storeDraft } = useWorkspace();

  // The shell and file explorer can both collapse. Size this by the available
  // reading pane so the connections button never toggles content below the fold.
  const reader = useRef<HTMLDivElement>(null);
  const returnFocus = useRef<HTMLElement>(null);
  const [narrow, setNarrow] = useState(false);
  const [showPanel, setShowPanel] = useState(true);
  const [drawer, setDrawer] = useState(false);
  useEffect(() => {
    if (!reader.current || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(([entry]) => {
      const small = entry.contentRect.width <= 760;
      setNarrow(small);
      if (!small) setDrawer(false);
    });
    observer.observe(reader.current);
    return () => observer.disconnect();
  }, []);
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
  const ink = useMemo(() => sectionInk(sectionColors(pages ?? [page]).get(page.id)), [pages, page]);
  const parents = ancestorIds(pages ?? [], page.id);
  const slug = (
    <span className="kb-crumbs" style={{ color: ink }}>
      <kind.glyph size={15} aria-hidden="true" />
      {parents.map((id) => (
        <Link key={id} href={pageHref(id)}>
          {pages?.find((p) => p.id === id)?.title}
        </Link>
      ))}
      {source ? <IdTag id={source.citation_prefix} /> : kind.label}
    </span>
  );

  return (
    <div ref={reader} className="kb-note" style={{ "--section": ink } as React.CSSProperties}>
      <PageFrame className="kb-reader">
        <PageHeader
          titleFace="sans"
          slug={slug}
          title={page.title}
          description={authorLine(page)}
          ruled={false}
          actions={
            <>
              <Button
                size="icon-sm"
                variant="ghost"
                aria-label="Toggle note connections"
                aria-expanded={narrow ? drawer : showPanel}
                aria-haspopup={narrow ? "dialog" : undefined}
                title="Toggle note connections"
                onClick={(event) => {
                  if (narrow) {
                    returnFocus.current = event.currentTarget;
                    setDrawer(true);
                  } else setShowPanel(!showPanel);
                }}
              >
                <PanelRight aria-hidden="true" />
              </Button>
              <DropdownMenu>
                <DropdownMenuTrigger
                  render={<Button size="icon-sm" variant="ghost" aria-label={`Actions for ${page.title}`} />}
                >
                  <Ellipsis aria-hidden="true" />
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
            </>
          }
        />

        <Tabs value={tab} onValueChange={(v) => setTab(v as TabKey)}>
          <TabsList aria-label="Page views" className="overflow-y-hidden">
            <TabsTab value="page">Read</TabsTab>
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
              <Markdown className="kb-prose" source={noteBody(page)} pages={pages} />
            ) : (
              <p className="max-w-[40rem] text-small text-muted-foreground">
                This page is empty.{" "}
                <button
                  type="button"
                  className="text-accent underline underline-offset-4"
                  onClick={() => setTab("edit")}
                >
                  Write something
                </button>{" "}
                and agents can read it.
              </p>
            )}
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
            storeDraft(page.id);
            refresh();
            toast({ title: "Page deleted", tone: "success" });
            router.push("/knowledge");
          }}
        />
      </PageFrame>
      {narrow ? (
        <Sheet open={drawer} onOpenChange={setDrawer}>
          <SheetContent className="kb-connections-sheet w-[min(22rem,94vw)]" finalFocus={returnFocus}
            style={{ "--section": ink } as React.CSSProperties}>
            <SheetHeader><SheetTitle>Note connections</SheetTitle></SheetHeader>
            <NotePanel page={page} pages={pages} reading={tab === "page"} reader={reader}
              onJump={(heading) => { returnFocus.current = heading; setDrawer(false); }} />
          </SheetContent>
        </Sheet>
      ) : showPanel && <NotePanel page={page} pages={pages} reading={tab === "page"} />}
    </div>
  );
}
