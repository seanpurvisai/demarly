"use client";
import { List, Network, Plug, Plus } from "lucide-react";
import Link from "next/link";
import { useCallback, useState, useSyncExternalStore } from "react";

import { Button, buttonVariants } from "@/components/ui/button";
import { AgentLogo } from "./agent-logo";
import { Page } from "@/components/ui/page";
import { PageHeader } from "@/components/ui/page-header";
import { Sheet, SheetBody, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import { SURFACES } from "@/lib/brand";

import { AgentDetail } from "./agent-detail";
import { AgentList } from "./agent-list";
import { AgentMap } from "./agent-map";
import { ErrorNotice } from "./error-notice";
import { useAgentEvents, useAgents, useManagedOptions } from "./hooks";
import { ManagedCreateSheet } from "./managed-create-sheet";
import { FirstAgent } from "./team-overview";
import { teamSummary } from "./team";
type View = "map" | "list";
const NARROW = "(max-width: 839px)";

function subscribe(cb: () => void) {
  const mq = window.matchMedia(NARROW);
  mq.addEventListener("change", cb);
  return () => mq.removeEventListener("change", cb);
}
function useNarrow(): boolean {
  return useSyncExternalStore(subscribe, () => window.matchMedia(NARROW).matches, () => false);
}

export function AgentsView() {
  const { data: agents, error, isLoading, isValidating, mutate } = useAgents();
  useAgentEvents();
  const narrow = useNarrow();
  const [choice, setChoice] = useState<View | null>(null);
  const view: View = choice ?? (narrow ? "list" : "map");
  const [openId, setOpenId] = useState<string | null>(null);
  const onOpen = useCallback((id: string) => setOpenId(id), []);
  const { options: managedOptions } = useManagedOptions();
  const [createOpen, setCreateOpen] = useState(false);

  const opened = agents?.find((a) => a.id === openId) ?? null;
  const onlyOrchestrator = !!agents && agents.every((a) => a.is_orchestrator);

  return (
    <Page width="full">
      <div className="mb-6 flex flex-wrap items-end justify-between gap-x-4 gap-y-3">
        <PageHeader
          title={SURFACES.agentMap}
          ruled={false}
          className="mb-0"
          description={onlyOrchestrator || !agents ? undefined : teamSummary(agents)}
        />
        {!onlyOrchestrator && agents ? (
          <div className="flex max-w-full flex-wrap items-center gap-2">
            <div role="group" aria-label="View" className="flex items-center rounded-lg border border-rule bg-surface-muted p-0.5">
              <Button variant={view === "map" ? "secondary" : "ghost"} size="sm" aria-label="Map" aria-pressed={view === "map"} onClick={() => setChoice("map")}>
                <Network size={15} aria-hidden="true" /><span className="hidden sm:inline">Map</span>
              </Button>
              <Button variant={view === "list" ? "secondary" : "ghost"} size="sm" aria-label="List" aria-pressed={view === "list"} onClick={() => setChoice("list")}>
                <List size={15} aria-hidden="true" /><span className="hidden sm:inline">List</span>
              </Button>
            </div>
            {managedOptions ? (
              <Button variant="secondary" onClick={() => setCreateOpen(true)}>
                <Plus size={15} aria-hidden="true" className="hidden sm:inline" /><span className="sm:hidden">New agent</span><span className="hidden sm:inline">Create an agent</span>
              </Button>
            ) : null}
            <Link href="/agents/new" aria-label="Connect an agent" className={buttonVariants({ variant: "primary" })}>
              <Plug size={15} aria-hidden="true" /><span>Connect<span className="hidden sm:inline"> an agent</span></span>
            </Link>
          </div>
        ) : null}
      </div>

      {error && !agents ? (
        <ErrorNotice error={error} what="agents" onRetry={() => void mutate()} retrying={isValidating} />
      ) : isLoading || !agents ? (
        <div className="flex flex-col gap-3" aria-busy="true">
          <Skeleton className="h-[320px] w-full" />
        </div>
      ) : onlyOrchestrator ? (
        <FirstAgent orchestrator={agents[0]} onOpen={onOpen} onCreate={managedOptions ? () => setCreateOpen(true) : undefined} />
      ) : view === "map" ? (
        <AgentMap agents={agents} selectedId={openId} onOpen={onOpen} />
      ) : (
        <AgentList agents={agents} selectedId={openId} onOpen={onOpen} />
      )}

      {managedOptions ? (
        <ManagedCreateSheet
          open={createOpen}
          onOpenChange={setCreateOpen}
          options={managedOptions}
          onCreated={async (created) => {
            // The real agent row exists already: show it as Setting up and open its detail.
            await mutate();
            setOpenId(created.agent_id);
          }}
        />
      ) : null}

      <Sheet open={!!opened} onOpenChange={(o) => !o && setOpenId(null)}>
        <SheetContent side="right" className="w-[min(34rem,100%)]">
          <SheetHeader>
            <SheetTitle><span className="flex items-center gap-3">{opened && <AgentLogo {...opened} />}{opened?.name ?? "Agent"}</span></SheetTitle>
            <SheetDescription>
              {opened ? (
                <Link href={`/agents/${opened.id}`} className="text-accent underline underline-offset-4">
                  Open as a page
                </Link>
              ) : null}
            </SheetDescription>
          </SheetHeader>
          <SheetBody>{openId ? <AgentDetail id={openId} onDeleted={() => setOpenId(null)} /> : null}</SheetBody>
        </SheetContent>
      </Sheet>
    </Page>
  );
}
