"use client";
// The "Computer screen" panel on a Demarly-run agent's page: a live thumbnail of its desktop and
// its state. Clicking the thumbnail opens the large live view, where a person can take control.
import { Maximize2, Monitor } from "lucide-react";
import { useCallback, useState } from "react";

import { Button } from "@/components/ui/button";
import { Notice } from "@/components/ui/notice";
import { SectionSlug } from "@/components/ui/section-slug";
import { Skeleton } from "@/components/ui/skeleton";
import { StatusPill } from "@/components/ui/status-pill";
import { Working } from "@/components/ui/working";
import { ApiError } from "@/lib/api";
import { formatRelative } from "@/lib/format";

import { computerApi } from "./api";
import { LiveViewDialog } from "./live-view";
import { canShowScreen, computerPill } from "./model";
import { useComputer, useThumbnail } from "./use-computer";

export function ComputerPanel({ agentId, agentName }: { agentId: string; agentName: string }) {
  const { data: status, error, isLoading, mutate } = useComputer(agentId);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const live = !!status && canShowScreen(status.state);
  // The thumbnail pauses while the large view is open: that view is already live.
  const thumbnail = useThumbnail(agentId, live && !open);
  const refresh = useCallback(() => mutate(), [mutate]);

  const start = async (reconnect: boolean) => {
    setBusy(true);
    setProblem(null);
    try {
      await mutate(await computerApi.start(agentId, reconnect), { revalidate: false });
    } catch (err) {
      setProblem(err instanceof ApiError && err.message ? err.message : "The screen could not start.");
      await mutate();
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="flex flex-col gap-3" aria-label="Computer screen">
      <SectionSlug>Computer screen</SectionSlug>
      {!status && isLoading ? (
        <Skeleton className="aspect-[16/10] w-full max-w-xl" />
      ) : !status ? (
        <p className="text-small text-muted-foreground">
          {error?.status === 404 ? "This API does not show agent screens yet." : "Could not read the state of this screen."}
        </p>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-3" aria-live="polite">
            <StatusPill status={computerPill(status).status} label={computerPill(status).label} />
            {thumbnail.failed && status.control.holder === "none" ? (
              <Button size="sm" pending={busy} onClick={() => void start(true)}>Reconnect</Button>
            ) : null}
            {live && status.last_screenshot_at ? (
              <span className="text-small text-muted-foreground">Updated {formatRelative(status.last_screenshot_at)}</span>
            ) : null}
          </div>

          {problem ? <Notice tone="danger" live title="That did not work">{problem}</Notice> : null}

          {live ? (
            <button
              type="button"
              onClick={() => setOpen(true)}
              aria-label={`Open the live screen of ${agentName}`}
              className="group relative block w-full max-w-xl overflow-hidden rounded-lg border border-rule bg-sunken text-left outline-none focus-visible:ring-2 focus-visible:ring-ring"
              style={{ aspectRatio: `${status.screen_width} / ${status.screen_height}` }}
            >
              {thumbnail.url ? (
                // eslint-disable-next-line @next/next/no-img-element -- a blob: URL of the latest frame
                <img src={thumbnail.url} alt="" className="absolute inset-0 h-full w-full object-contain" />
              ) : (
                <span className="absolute inset-0 flex items-center justify-center">
                  {thumbnail.failed ? <span className="text-small text-muted-foreground">No frame yet</span> : <Working label="Loading the screen" />}
                </span>
              )}
              <span className="absolute right-2 bottom-2 inline-flex items-center gap-1.5 rounded-sm border border-rule bg-surface px-2 py-1 text-caption text-foreground group-hover:bg-raised">
                <Maximize2 className="size-3.5" aria-hidden="true" />
                Open live view
              </span>
            </button>
          ) : (
            <div
              className="flex w-full max-w-xl flex-col items-center justify-center gap-3 rounded-lg border border-dashed border-rule bg-sunken p-6 text-center"
              style={{ aspectRatio: `${status.screen_width} / ${status.screen_height}` }}
            >
              <Monitor className="size-6 text-muted-foreground" aria-hidden="true" />
              {status.state === "booting" ? (
                <Working label={status.message} />
              ) : (
                <p className="max-w-sm text-small text-muted-foreground">{status.message}</p>
              )}
              {status.state === "stopped" ? (
                <Button size="sm" pending={busy} onClick={() => void start(false)}>
                  Start screen
                </Button>
              ) : status.state === "error" ? (
                <Button size="sm" pending={busy} onClick={() => void start(true)}>
                  Reconnect
                </Button>
              ) : null}
            </div>
          )}

          {live ? (
            <p className="text-caption text-muted-foreground">
              {status.control.holder === "you"
                ? "You are in control of this screen."
                : status.agent_working
                  ? "It is working. You can watch now and take control when it finishes."
                  : "Open the live view to watch, or take control to click and type."}
            </p>
          ) : null}

          <LiveViewDialog agentId={agentId} agentName={agentName} status={status} open={open} onOpenChange={setOpen} onChanged={refresh} />
        </>
      )}
    </section>
  );
}
