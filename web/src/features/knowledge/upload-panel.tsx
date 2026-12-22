"use client";
// Drop zone plus the live per-file queue: progress while sending, the outcome after, retry and dismiss.
import { Check, ClipboardPaste, X } from "lucide-react";
import Link, { useSample } from "@/lib/workspace";

import { Button } from "@/components/ui/button";
import { DropZone } from "@/components/ui/drop-zone";
import { List, ListRow } from "@/components/ui/list";
import { StatusPill } from "@/components/ui/status-pill";
import { formatBytes } from "@/lib/format";
import { cn } from "@/lib/utils";

import { pageHref } from "./api";
import { SAMPLE_FILES } from "./client";
import { useSources } from "./hooks";
import { useRetrySource } from "./source-list";
import { useUploads, type UploadItem } from "./uploads";

export function UploadPanel({ onPasteText }: { onPasteText?: () => void }) {
  const sample = useSample();
  const { items, add, clearFinished } = useUploads();
  const { data: sources } = useSources();
  const finished = new Set(
    items
      .filter(
        (i) => i.state === "done" && (sources?.find((s) => s.id === i.source?.id) ?? i.source)?.status === "ready",
      )
      .map((i) => i.id),
  );
  return (
    <div className="flex flex-col gap-3">
      <div className="kb-upload">
        <DropZone
          className="kb-drop"
          onFiles={add}
          title="Drop or choose files"
          accept={sample ? SAMPLE_FILES : undefined}
          hint={sample ? "Local Markdown, text or CSV · 256 KB" : "PDF, Word, Markdown, text and CSV"}
        />
        {onPasteText && (
          <Button variant="ghost" size="icon-sm" aria-label="Paste text" title="Paste text" onClick={onPasteText}>
            <ClipboardPaste aria-hidden="true" />
          </Button>
        )}
      </div>
      {items.length > 0 ? (
        <section aria-label="Uploads" className="rounded-sm border border-rule">
          <div className="flex items-center justify-between gap-2 border-b border-rule px-3 py-2">
            <h3 className="text-small font-semibold">Uploads</h3>
            {finished.size > 0 ? (
              <Button variant="ghost" size="sm" onClick={() => clearFinished(finished)}>
                Clear finished
              </Button>
            ) : null}
          </div>
          <List className="max-h-44 overflow-y-auto">
            {items.map((i) => (
              <UploadRow key={i.id} item={i} />
            ))}
          </List>
        </section>
      ) : null}
    </div>
  );
}

function UploadRow({ item }: { item: UploadItem }) {
  const { retry, dismiss } = useUploads();
  const { file, state } = item;
  const { data: sources } = useSources();
  const ingest = useRetrySource();
  // The live copy of the source (kept current by the event stream) beats the snapshot taken at upload time.
  const source = (item.source && sources?.find((s) => s.id === item.source!.id)) || item.source;
  return (
    <ListRow className="items-start py-3">
      <div className="flex min-w-0 flex-1 flex-col gap-1.5">
        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5">
          <span className="min-w-0 truncate font-semibold" title={file.name}>
            {file.name}
          </span>
          <span className="text-caption font-normal text-muted-foreground tabular">{formatBytes(file.size)}</span>
        </div>

        {state === "queued" ? (
          <span className="text-caption font-normal text-muted-foreground">Waiting to upload</span>
        ) : null}

        {state === "uploading" ? (
          <div className="flex items-center gap-3">
            <div
              role="progressbar"
              aria-label={`Uploading ${file.name}`}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={item.percent}
              className="h-1.5 w-full max-w-64 border border-rule bg-surface"
            >
              <div className="h-full bg-primary" style={{ width: `${item.percent}%` }} />
            </div>
            <span className="text-caption font-normal text-muted-foreground tabular">{item.percent}%</span>
          </div>
        ) : null}

        {state === "done" ? (
          <span className="flex flex-wrap items-center gap-x-3 gap-y-1 text-caption font-normal">
            <span className="inline-flex items-center gap-1.5 text-foreground">
              <Check className="size-3.5" aria-hidden="true" />
              Uploaded
            </span>
            {source ? <StatusPill status={source.status} variant="plain" /> : null}
            {source?.page_id ? (
              <Link href={pageHref(source.page_id)} className="text-accent underline underline-offset-4">
                Open page
              </Link>
            ) : (
              <span className="text-muted-foreground">{source?.error || "Preparing the page for the graph."}</span>
            )}
          </span>
        ) : null}

        {state === "failed" ? (
          <span className="flex items-start gap-1.5 text-caption font-normal text-danger" role="alert">
            <X className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
            <span>
              <span className="font-semibold">Not uploaded.</span> {item.error}
            </span>
          </span>
        ) : null}
      </div>
      <div className={cn("flex shrink-0 items-center gap-1")}>
        {source?.status === "failed" && (
          <Button size="sm" pending={ingest.pending} onClick={() => void ingest.retry(source.id)}>
            Retry ingest
          </Button>
        )}
        {state === "failed" ? (
          <Button size="sm" onClick={() => retry(item.id)}>
            Retry
          </Button>
        ) : null}
        <Button size="sm" variant="ghost" onClick={() => dismiss(item.id)} aria-label={`Dismiss ${file.name}`}>
          {state === "uploading" || state === "queued" ? "Cancel" : "Dismiss"}
        </Button>
      </div>
    </ListRow>
  );
}
