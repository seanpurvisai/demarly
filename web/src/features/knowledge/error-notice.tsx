"use client";
import { Button } from "@/components/ui/button";
import { Notice } from "@/components/ui/notice";

import { describeKbError } from "./errors";

/** A calm page-level notice for a failed read, with Retry. */
export function ErrorNotice({ error, onRetry, className }: { error: unknown; onRetry?: () => void; className?: string }) {
  const { title, detail } = describeKbError(error);
  return (
    <Notice
      tone="attention"
      title={title}
      className={className}
      live
      action={
        onRetry ? (
          <Button size="sm" onClick={onRetry}>
            Retry
          </Button>
        ) : undefined
      }
    >
      {detail}
    </Notice>
  );
}
