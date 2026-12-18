"use client";
import { Plus } from "lucide-react";
import { useMemo, useState } from "react";
import { Button } from "@/components/ui/button";
import { Page } from "@/components/ui/page";
import { PageHeader } from "@/components/ui/page-header";
import { Working } from "@/components/ui/working";
import { useSources, useTree } from "./hooks";
import { NewPageDialog } from "./new-page-dialog";
import { PageTree } from "./page-tree";
import { buildTree } from "./tree";
import { SourceList } from "./source-list";
import { ErrorNotice } from "./error-notice";

export function BrowsePages() {
  const tree = useTree(),
    sources = useSources();
  const [creating, setCreating] = useState(false);
  const roots = useMemo(() => buildTree(tree.data ?? []), [tree.data]);
  return (
    <Page>
      <PageHeader
        title="Browse pages"
        actions={
          <Button variant="primary" onClick={() => setCreating(true)}>
            <Plus />
            New page
          </Button>
        }
      />
      <div className="kb-browse">
        <section aria-label="Page tree">
          {tree.error ? (
            <ErrorNotice error={tree.error} onRetry={() => void tree.mutate()} />
          ) : tree.data ? (
            <PageTree roots={roots} selectedId={null} ancestors={[]} />
          ) : (
            <Working label="Loading pages" />
          )}
        </section>
        <section id="sources">
          <h2>Sources</h2>
          {sources.error ? (
            <ErrorNotice error={sources.error} onRetry={() => void sources.mutate()} />
          ) : !sources.data ? (
            <Working label="Loading sources" />
          ) : sources.data.length ? (
            <SourceList sources={sources.data} />
          ) : (
            <p>No sources yet.</p>
          )}
        </section>
      </div>
      <NewPageDialog open={creating} onOpenChange={setCreating} />
    </Page>
  );
}
