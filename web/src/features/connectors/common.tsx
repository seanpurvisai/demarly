"use client";
import { useState, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { Notice } from "@/components/ui/notice";
import { isApiError } from "@/lib/api";
import { cn } from "@/lib/utils";

import { useConnectorsDemo } from "./demo-context";

/**
 * Logo from the provider, or a plate with the app's initial when there is none or it fails to load.
 * Demo pages show the bundled mark for `toolkit` and never request `logoUrl`.
 */
export function ConnectorLogo({ name, logoUrl, toolkit, className }: {
  name: string;
  logoUrl: string | null;
  toolkit?: string;
  className?: string;
}) {
  const demo = useConnectorsDemo();
  const [failedUrl, setFailedUrl] = useState<string | null>(null);
  const words = name.replace(/\s*\(built-in\)$/, "").trim().split(/\s+/);
  const initial = words.slice(0, 2).map((word) => word[0]).join("").toUpperCase() || "?";
  const plate = "flex size-11 shrink-0 items-center justify-center rounded-[11px] border border-rule bg-surface-muted";
  const mark = toolkit ? demo?.mark(toolkit) : null;
  if (mark) return <span aria-hidden="true" className={cn(plate, "bg-surface text-foreground", className)}>{mark}</span>;
  if (demo || !logoUrl || failedUrl === logoUrl) {
    return (
      <span aria-hidden="true" className={cn(plate, "text-small font-semibold", className)}>
        {initial}
      </span>
    );
  }
  return (
    <span aria-hidden="true" className={cn(plate, "bg-surface dark:bg-foreground/90", className)}>
      {/* eslint-disable-next-line @next/next/no-img-element -- provider logos come from arbitrary hosts */}
      <img src={logoUrl} alt="" width={28} height={28} className="size-[66%] object-contain" loading="lazy" decoding="async" onError={() => setFailedUrl(logoUrl)} />
    </span>
  );
}

/** A calm notice for a failed read: API down, feature missing, or a server error. Never throws. */
export function LoadError({ error, what, onRetry }: { error: unknown; what: string; onRetry?: () => void }) {
  let title = `${what} did not load.`;
  let body: ReactNode = "Try again in a moment.";
  if (isApiError(error)) {
    if (error.isNetwork) {
      title = "Cannot reach the Demarly API.";
      body = "Start it and this page fills in. Nothing you have set up is lost.";
    } else if (error.status === 404 || error.status === 501) {
      title = `${what} are not available yet.`;
      body = "The connectors feature is not switched on for this API.";
    } else {
      body = error.message;
    }
  }
  return (
    <Notice
      tone="attention"
      title={title}
      live
      action={
        onRetry ? (
          <Button size="sm" onClick={onRetry}>
            Try again
          </Button>
        ) : undefined
      }
    >
      {body}
    </Notice>
  );
}

export function errorMessage(err: unknown, fallback = "That did not work. Try again."): string {
  return err instanceof Error && err.message ? err.message : fallback;
}
