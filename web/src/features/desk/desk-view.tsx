"use client";
// /desk: the open thread, with the threads rail and Needs you beside it. Both collapse. Needs you opens
// on request, from here or from the shell's top bar. Narrow screens show them as sheets.
import "./desk.css";
import { Maximize, Minimize, PanelLeft, PanelRight } from "lucide-react";
import { usePathname, useRouter, useSearchParams } from "@/lib/workspace";
import { useEffect, useState } from "react";

import { useNeedsYouCount } from "@/components/shell/needs-you";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import { useAgents } from "@/features/agents/hooks";
import { errorText } from "@/features/handoffs/load-error";
import { SURFACES } from "@/lib/brand";
import { useFullscreen } from "@/lib/use-fullscreen";

import { Composer } from "./composer";
import { useDeskClient, useDeskEvents, useIsMedium, useIsWide, useNeedsYouList, useThreads } from "./hooks";
import { NeedsYouPanel } from "./needs-you-panel";
import { NEEDS_YOU_HREF, needsYouHref, threadHref } from "./routes";
import { EmptyDesk, ThreadPane } from "./thread-view";
import { ThreadsRail } from "./threads-rail";

/** Keeps the shell's top-bar count current. Mount it once on any page that should drive it. */
export function NeedsYouSync() {
  const { data } = useNeedsYouList();
  useDeskEvents();
  const params = useSearchParams();
  const href = usePathname() === "/desk"
    ? needsYouHref(params.get("thread"), params.get("new") === "1")
    : NEEDS_YOU_HREF;
  useNeedsYouCount(data ? data.counts.total : null, href);
  return null;
}

function NewThreadPane({ actions }: { actions?: React.ReactNode }) {
  const { deskApi, refreshDesk } = useDeskClient();
  const router = useRouter();
  const agents = useAgents();
  return (
    <>
      <header className="flex min-h-12 flex-wrap items-center gap-x-2 gap-y-2 border-b border-rule px-4 py-2 md:px-6">
        <h1 className="min-w-0 flex-1 truncate font-display text-section">New thread</h1>
        {actions}
      </header>
      <div className="flex min-h-0 flex-1 flex-col overflow-y-auto py-6">
        <div className="mx-auto my-auto w-full max-w-[54rem] md:pb-[8vh]">
          <EmptyDesk />
          <Composer
            agents={agents.data}
            agentsError={!!agents.error && !agents.data}
            openHandoff={null}
            block={null}
            autoFocus
            suggestAgents
            onSend={async (text) => {
              try {
                const thread = await deskApi.createThread("");
                await deskApi.post(thread.id, text);
                await refreshDesk();
                router.replace(threadHref(thread.id));
              } catch (err) {
                throw new Error(errorText(err, "Could not start the thread."));
              }
            }}
          />
        </div>
      </div>
    </>
  );
}

export function DeskView() {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const threadId = params.get("thread");
  const wantsNew = params.get("new") === "1";
  const needsParam = params.get("needs") === "1";

  const threads = useThreads("false");
  const needs = useNeedsYouList();
  // Live refresh and the top-bar count come from <NeedsYouSync />, mounted once in the app layout.

  const wide = useIsWide();
  const medium = useIsMedium();
  const { fullscreen, toggle: toggleFullscreen, panel } = useFullscreen<HTMLDivElement>();
  const [railOpen, setRailOpen] = useState(false);
  const [railCollapsed, setRailCollapsed] = useState(false);
  // Full screen starts with the conversation alone and leaves the regular layout as it was.
  const [fullRailOpen, setFullRailOpen] = useState(false);
  const showThreads = !medium ? railOpen : fullscreen ? fullRailOpen : !railCollapsed;

  // With nothing chosen, open the most recent thread. "New thread" asks for a blank one with ?new=1.
  const latest = threads.data?.[0]?.id ?? null;
  useEffect(() => {
    if (!threadId && !wantsNew && latest) router.replace(needsParam ? needsYouHref(latest) : threadHref(latest));
  }, [threadId, wantsNew, latest, needsParam, router]);

  const total = needs.data?.counts.total ?? 0;
  const needsPanel = (
    <NeedsYouPanel data={needs.data} error={needs.error} isLoading={needs.isLoading} onRetry={() => void needs.mutate()} />
  );

  const setNeeds = (open: boolean) => {
    const next = new URLSearchParams(params.toString());
    if (open) next.set("needs", "1");
    else next.delete("needs");
    const qs = next.toString();
    router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false });
  };

  const toggleThreads = () => {
    if (!medium) setRailOpen(!railOpen);
    else if (fullscreen) setFullRailOpen(!fullRailOpen);
    else setRailCollapsed(!railCollapsed);
  };

  const fullscreenLabel = fullscreen ? "Exit full screen" : "Full screen group chat";
  const actions = (
    <div className="desk-actions flex shrink-0 items-center gap-1">
      <Button variant="ghost" size="sm" aria-label="Threads" aria-expanded={showThreads}
        title={showThreads ? "Hide threads" : "Show threads"} onClick={toggleThreads}>
        <PanelLeft aria-hidden="true" /> <span>Threads</span>
      </Button>
      <Button variant="ghost" size="sm" aria-label={total ? `Needs you, ${total} waiting` : "Needs you"} aria-expanded={needsParam}
        title={needsParam ? "Hide Needs you" : "Show Needs you"} onClick={() => setNeeds(!needsParam)}>
        <PanelRight aria-hidden="true" /> <span>Needs you</span>
        {/* The shell's top bar shows the count, except when full screen covers it. */}
        {fullscreen && total ? <Badge variant="attention">{total}</Badge> : null}
      </Button>
      <Button variant="ghost" size="sm" aria-label={fullscreenLabel} title={fullscreenLabel} onClick={toggleFullscreen}>
        {fullscreen ? <Minimize aria-hidden="true" /> : <Maximize aria-hidden="true" />}
        <span>{fullscreen ? "Exit" : "Full screen"}</span>
      </Button>
    </div>
  );

  const waiting = !threadId && !wantsNew && (threads.isLoading || !!latest);

  return (
    <div ref={panel} className={fullscreen ? "fixed inset-0 z-40 flex bg-background" : "flex h-full w-full"}>
      {medium ? (
        <aside hidden={!showThreads} aria-label="Threads" className="w-60 shrink-0 border-r border-rule bg-surface-muted/60">
          <ThreadsRail selectedId={threadId} />
        </aside>
      ) : (
        <Sheet open={railOpen} onOpenChange={setRailOpen}>
          <SheetContent side="left" className="w-[min(20rem,90vw)] bg-surface-muted [&_nav>div:first-child]:pr-14">
            <SheetHeader className="sr-only">
              <SheetTitle>Threads</SheetTitle>
              <SheetDescription>Switch between desk threads.</SheetDescription>
            </SheetHeader>
            <ThreadsRail selectedId={threadId} onNavigate={() => setRailOpen(false)} />
          </SheetContent>
        </Sheet>
      )}

      <section aria-label={SURFACES.desk} className="desk-conversation flex min-w-0 flex-1 flex-col">
        {threadId ? (
          <ThreadPane threadId={threadId} actions={actions} />
        ) : waiting ? (
          <div className="flex flex-1 flex-col gap-4 p-6" aria-busy="true">
            <div className="flex items-center justify-between gap-4">
              <Skeleton className="h-5 w-1/3" />
              {actions}
            </div>
            <Skeleton className="h-16 w-full" />
          </div>
        ) : (
          <NewThreadPane actions={actions} />
        )}
      </section>

      {wide ? (
        <aside hidden={!needsParam} aria-label="Needs you" className="w-76 shrink-0 border-l border-rule bg-surface-muted/60">
          {needsPanel}
        </aside>
      ) : (
        <Sheet open={needsParam} onOpenChange={(open) => setNeeds(open)}>
          <SheetContent side="right" className="w-[min(26rem,100%)] [&_section>div:first-child]:pr-14">
            <SheetHeader className="sr-only">
              <SheetTitle>Needs you</SheetTitle>
              <SheetDescription>Approvals, questions and failed handoffs.</SheetDescription>
            </SheetHeader>
            {needsPanel}
          </SheetContent>
        </Sheet>
      )}
    </div>
  );
}
