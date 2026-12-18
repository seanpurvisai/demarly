"use client";
import { Button } from "@/components/ui/button";
import { Notice } from "@/components/ui/notice";
import { API_BASE_URL, isApiError } from "@/lib/api";

/** A calm notice for a failed read: API down, feature missing or a server error. Never throws. */
export function LoadError({ error, what, onRetry }: { error: unknown; what: string; onRetry?: () => void }) {
  let title = `Could not load ${what}`;
  let body = isApiError(error) ? error.message : "Try again in a moment.";
  if (isApiError(error)) {
    if (error.status === 0) {
      title = `Cannot reach the API to load ${what}`;
      body = `Looking for it at ${API_BASE_URL}. This fills in once it answers.`;
    } else if (error.status === 404 || error.status === 501) {
      title = `${what[0].toUpperCase()}${what.slice(1)} are not available`;
      body = "This API does not have the Desk and handoff routes switched on, or the item no longer exists.";
    }
  }
  return (
    <Notice
      tone="attention"
      title={title}
      live
      action={
        onRetry ? (
          <Button variant="secondary" size="sm" onClick={onRetry}>
            Try again
          </Button>
        ) : undefined
      }
    >
      {body}
    </Notice>
  );
}

export function errorText(err: unknown, fallback = "That did not work. Try again."): string {
  return err instanceof Error && err.message ? err.message : fallback;
}
