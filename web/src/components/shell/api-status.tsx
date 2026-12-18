"use client";

import { TriangleAlert } from "lucide-react";

import { Button } from "@/components/ui/button";
import { API_BASE_URL, type ApiError } from "@/lib/api";

/**
 * Quiet one-line banner under the top bar when GET /me fails. The shell keeps working; pages
 * show their own empty or error states.
 */
export function ApiStatusBanner({ error, onRetry, retrying }: { error: ApiError | undefined; onRetry: () => void; retrying: boolean }) {
  if (!error) return null;
  const unreachable = error.status === 0 || error.status >= 500;
  return (
    <div role="status" className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-attention/25 bg-attention-soft px-4 py-2 text-small md:px-6">
      <TriangleAlert className="size-4 shrink-0 text-attention" aria-hidden="true" />
      <p className="min-w-0 flex-1 text-foreground">
        {unreachable ? (
          <>
            <span className="font-medium">Cannot reach the Demarly API.</span>{" "}
            <span className="text-muted-foreground">
              Looking for it at <code className="text-foreground">{API_BASE_URL}</code>. Pages fill in once it answers.
            </span>
          </>
        ) : (
          <>
            <span className="font-medium">The API answered with an error.</span>{" "}
            <span className="text-muted-foreground">{error.message}</span>
          </>
        )}
      </p>
      <Button variant="ghost" size="sm" onClick={onRetry} pending={retrying}>
        Try again
      </Button>
    </div>
  );
}
