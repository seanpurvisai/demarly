"use client";
import { Button } from "@/components/ui/button";
import { Notice } from "@/components/ui/notice";
import { API_BASE_URL, type ApiError } from "@/lib/api";

/** Calm, specific message for a failed read. The API being down or the feature missing never crashes a view. */
export function describeError(error: ApiError, what: string): { title: string; detail: string } {
  if (error.status === 0) {
    return { title: `Cannot reach the API to load ${what}`, detail: `Looking for it at ${API_BASE_URL}. This page fills in once it answers.` };
  }
  if (error.status === 404) {
    return { title: `${capitalise(what)} are not available yet`, detail: "This API does not have the agents feature switched on." };
  }
  return { title: `Could not load ${what}`, detail: error.message };
}

function capitalise(s: string) {
  return s ? s[0].toUpperCase() + s.slice(1) : s;
}

export function ErrorNotice({ error, what, onRetry, retrying }: { error: ApiError; what: string; onRetry?: () => void; retrying?: boolean }) {
  const { title, detail } = describeError(error, what);
  return (
    <Notice
      tone="attention"
      title={title}
      live
      action={
        onRetry ? (
          <Button variant="secondary" size="sm" onClick={onRetry} pending={retrying}>
            Try again
          </Button>
        ) : undefined
      }
    >
      {detail}
    </Notice>
  );
}

/** Message for a failed action, safe to show in a toast or inline. */
export function actionMessage(err: unknown): string {
  return err instanceof Error && err.message ? err.message : "That did not work. Try again.";
}
