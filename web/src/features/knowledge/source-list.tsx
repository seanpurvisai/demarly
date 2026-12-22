"use client";
// Sources with live status. Ready sources link to their page; failed ones show the error and retry.
import { Ellipsis } from "lucide-react";
import Link, { useSample } from "@/lib/workspace";
import { useState } from "react";
import { useSWRConfig } from "swr";

import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { IdTag } from "@/components/ui/id-tag";
import { List, ListRow } from "@/components/ui/list";
import { StatusPill } from "@/components/ui/status-pill";
import { useToast } from "@/components/ui/toast";
import { formatBytes, formatRelative } from "@/lib/format";

import { KB_PATHS, pageHref, sourceDownloadUrl } from "./api";
import { useKnowledgeApi } from "./client";
import { useRefreshKnowledge } from "./hooks";
import { mergeSource } from "./live";
import type { Source } from "./types";

export function SourceList({ sources, limit }: { sources: Source[]; limit?: number }) {
  const shown = limit ? sources.slice(0, limit) : sources;
  return (
    <List aria-label="Sources" className="rounded-sm border border-rule">
      {shown.map((s) => (
        <SourceRow key={s.id} source={s} />
      ))}
    </List>
  );
}

export function SourceActionsMenu({ source, onDelete }: { source: Source; onDelete: () => void }) {
  const sample = useSample();
  return (
    <DropdownMenu>
      <DropdownMenuTrigger render={<Button variant="ghost" size="icon-sm" aria-label={`Actions for ${source.title}`} />}>
        <Ellipsis aria-hidden="true" />
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        {source.page_id ? <DropdownMenuItem render={<Link href={pageHref(source.page_id)} />}>Open page</DropdownMenuItem> : null}
        {!sample && <DropdownMenuItem render={<a href={sourceDownloadUrl(source.id)} download />}>Download original</DropdownMenuItem>}
        <DropdownMenuSeparator />
        <DropdownMenuItem variant="danger" onClick={onDelete}>
          Delete source…
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

/** Retry a failed source and keep the cache current. */
export function useRetrySource() {
  const knowledgeApi = useKnowledgeApi();
  const { toast } = useToast();
  const { mutate } = useSWRConfig();
  const [pending, setPending] = useState(false);
  const retry = async (id: string) => {
    setPending(true);
    try {
      const next = await knowledgeApi.retrySource(id);
      void mutate(KB_PATHS.sources, (cur: Source[] | undefined) => mergeSource(cur, next), { revalidate: false });
      void mutate(KB_PATHS.source(id), next, { revalidate: false });
      toast({ title: "Retrying", description: next.title, tone: "neutral" });
    } catch (err) {
      toast({ title: "Could not retry", description: err instanceof Error ? err.message : undefined, tone: "danger" });
    } finally {
      setPending(false);
    }
  };
  return { retry, pending };
}

/** Delete a source after confirmation: page, records and the stored original go with it. */
export function DeleteSourceDialog({
  source,
  open,
  onOpenChange,
  onDeleted,
}: {
  source: Source;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onDeleted?: () => void;
}) {
  const knowledgeApi = useKnowledgeApi();
  const { toast } = useToast();
  const refresh = useRefreshKnowledge();
  return (
    <ConfirmDialog
      open={open}
      onOpenChange={onOpenChange}
      title={`Delete "${source.title}"?`}
      description="This removes the source, its page, its records and the stored original. Agents can no longer cite it. This cannot be undone."
      confirmLabel="Delete source"
      destructive
      onConfirm={async () => {
        await knowledgeApi.deleteSource(source.id);
        refresh();
        toast({ title: "Source deleted", tone: "success" });
        onDeleted?.();
      }}
    />
  );
}

function SourceRow({ source }: { source: Source }) {
  const [confirming, setConfirming] = useState(false);
  const { retry, pending } = useRetrySource();
  const title = source.page_id && source.status === "ready" ? (
    <Link href={pageHref(source.page_id)} className="truncate font-semibold underline-offset-4 hover:underline">
      {source.title}
    </Link>
  ) : (
    <span className="truncate font-semibold">{source.title}</span>
  );
  const meta = [source.filename && source.filename !== source.title ? source.filename : null, source.bytes != null ? formatBytes(source.bytes) : null]
    .filter(Boolean)
    .join(" · ");
  return (
    <ListRow className="items-start py-3">
      <div className="flex min-w-0 flex-1 flex-col gap-0.5">
        <div className="flex min-w-0 items-baseline gap-2">
          <IdTag id={source.citation_prefix} />
          {title}
        </div>
        <p className="text-caption font-normal text-muted-foreground tabular">
          {meta ? `${meta} · ` : ""}
          {formatRelative(source.created_at)}
        </p>
        {source.status === "failed" ? (
          <p className="text-caption font-normal text-danger" role="status">
            {source.error || "Preparing this source failed."}
          </p>
        ) : null}
      </div>
      <div className="flex shrink-0 items-center gap-1">
        <StatusPill status={source.status} />
        {source.status === "failed" ? (
          <Button size="sm" pending={pending} onClick={() => void retry(source.id)}>
            Retry
          </Button>
        ) : null}
        <SourceActionsMenu source={source} onDelete={() => setConfirming(true)} />
      </div>
      <DeleteSourceDialog source={source} open={confirming} onOpenChange={setConfirming} />
    </ListRow>
  );
}
