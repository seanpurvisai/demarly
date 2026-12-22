"use client";
// Source details for a page that came from a dropped file or pasted text.
import { Download } from "lucide-react";
import { useRouter, useSample } from "@/lib/workspace";
import { useState, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { IdTag } from "@/components/ui/id-tag";
import { Notice } from "@/components/ui/notice";
import { SkeletonRows } from "@/components/ui/skeleton";
import { StatusPill } from "@/components/ui/status-pill";
import { formatBytes, formatDateTime } from "@/lib/format";

import { sourceDownloadUrl } from "./api";
import { ErrorNotice } from "./error-notice";
import { useSource } from "./hooks";
import { DeleteSourceDialog, useRetrySource } from "./source-list";

export function SourceTab({ sourceId }: { sourceId: string | null }) {
  const router = useRouter();
  const sample = useSample();
  const { data: source, error, mutate } = useSource(sourceId);
  const { retry, pending } = useRetrySource();
  const [confirming, setConfirming] = useState(false);

  if (!sourceId) {
    return <p className="max-w-[40rem] text-small text-muted-foreground">This page was written here. It did not come from a dropped file.</p>;
  }
  if (error && !source) return <ErrorNotice error={error} onRetry={() => void mutate()} />;
  if (!source) return <SkeletonRows rows={4} />;

  const rows: [string, ReactNode][] = [
    ["Citation prefix", <IdTag key="id" id={source.citation_prefix} />],
    ["File name", source.filename ?? "Pasted text"],
    ["Type", source.mime ?? "Unknown"],
    ["Size", source.bytes != null ? <span className="tabular">{formatBytes(source.bytes)}</span> : "Unknown"],
    ["Added", <span key="at" className="tabular">{formatDateTime(source.created_at)}</span>],
    ["Status", <StatusPill key="st" status={source.status} />],
  ];

  return (
    <div className="flex max-w-[40rem] flex-col gap-5">
      {source.status === "failed" ? (
        <Notice
          tone="danger"
          title="This source could not be prepared"
          live
          action={
            <Button size="sm" pending={pending} onClick={() => void retry(source.id)}>
              Retry
            </Button>
          }
        >
          {source.error || "The API did not say why. Retry, or download the original to check the file."}
        </Notice>
      ) : null}
      <dl className="border-t border-rule">
        {rows.map(([label, value]) => (
          <div key={label} className="grid grid-cols-[9rem_1fr] items-center gap-3 border-b border-rule py-2.5 text-small">
            <dt className="text-muted-foreground">{label}</dt>
            <dd className="min-w-0 break-words">{value}</dd>
          </div>
        ))}
      </dl>
      <div className="flex flex-wrap items-center gap-2">
        {!sample && <Button render={<a href={sourceDownloadUrl(source.id)} download />} nativeButton={false}>
          <Download aria-hidden="true" />
          Download original
        </Button>}
        <Button variant="danger-ghost" onClick={() => setConfirming(true)}>
          Delete source…
        </Button>
      </div>
      <DeleteSourceDialog source={source} open={confirming} onOpenChange={setConfirming} onDeleted={() => router.push("/knowledge")} />
    </div>
  );
}
