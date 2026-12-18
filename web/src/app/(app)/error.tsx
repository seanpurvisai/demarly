"use client";
// Error boundary for cockpit pages: the shell stays up, the page shows what failed.
import { useEffect } from "react";

import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { Page } from "@/components/ui/page";

export default function AppError({ error, reset }: { error: Error & { digest?: string }; reset: () => void }) {
  useEffect(() => {
    console.error(error);
  }, [error]);
  return (
    <Page>
      <EmptyState
        title="This page hit a problem"
        description={error.message || "Something went wrong while drawing this page."}
        action={
          <Button variant="secondary" onClick={reset}>
            Try again
          </Button>
        }
        footnote={error.digest ? `Reference ${error.digest}` : undefined}
      />
    </Page>
  );
}
