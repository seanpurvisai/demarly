"use client";
// The append-only log of everything that changed in knowledge, and the zip export.
import { Download } from "lucide-react";
import Link from "@/lib/workspace";

import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { Page } from "@/components/ui/page";
import { PageHeader } from "@/components/ui/page-header";
import { SkeletonRows } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatDateTime, formatRelative } from "@/lib/format";

import { pageHref } from "./api";
import { useExportUrl } from "./client";
import { ErrorNotice } from "./error-notice";
import { useLog } from "./hooks";

/** "page.update" -> "Page update". */
function actionWord(action: string): string {
  const w = action.replace(/[._-]+/g, " ").trim();
  return w ? w[0].toUpperCase() + w.slice(1) : "Change";
}

export function ChangeLog() {
  const exportAllUrl = useExportUrl();
  const { data, error, mutate } = useLog(100);
  return (
    <Page width="default">
      <PageHeader
        slug="History"
        title="Change log"
        description="Every page, source and proposal change, newest first."
        actions={
          <Button render={<a href={exportAllUrl()} download />} nativeButton={false}>
            <Download aria-hidden="true" />
            Export all
          </Button>
        }
      />
      {error && !data ? (
        <ErrorNotice error={error} onRetry={() => void mutate()} />
      ) : !data ? (
        <SkeletonRows rows={6} />
      ) : data.length === 0 ? (
        <EmptyState size="inline" className="px-0" title="Nothing has changed yet" description="Adding a source, editing a page or accepting a proposal is recorded here." />
      ) : (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>When</TableHead>
              <TableHead>Who</TableHead>
              <TableHead>What</TableHead>
              <TableHead>Page</TableHead>
              <TableHead>Note</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {data.map((e) => (
              <TableRow key={e.id}>
                <TableCell className="whitespace-nowrap text-muted-foreground" title={formatDateTime(e.created_at)}>
                  {formatRelative(e.created_at)}
                </TableCell>
                <TableCell className="whitespace-nowrap">
                  {e.actor.label}
                  <span className="text-muted-foreground"> ({e.actor.type})</span>
                </TableCell>
                <TableCell className="whitespace-nowrap">{actionWord(e.action)}</TableCell>
                <TableCell className="max-w-64 truncate">
                  {e.page_id && e.page_title ? (
                    <Link href={pageHref(e.page_id)} className="underline underline-offset-4">
                      {e.page_title}
                    </Link>
                  ) : (
                    (e.page_title ?? "")
                  )}
                </TableCell>
                <TableCell className="max-w-80 truncate text-muted-foreground" title={e.note ?? undefined}>
                  {e.note}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
    </Page>
  );
}
