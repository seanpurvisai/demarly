"use client";
import { Plug, Plus } from "lucide-react";
import Link from "next/link";
import { useCallback, useState } from "react";

import { Button, buttonVariants } from "@/components/ui/button";
import { AgentLogo } from "./agent-logo";
import { Page } from "@/components/ui/page";
import { PageHeader } from "@/components/ui/page-header";
import { Sheet, SheetBody, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import { SURFACES } from "@/lib/brand";
import { useMedia } from "@/lib/use-media";

import { AgentDetail } from "./agent-detail";
import { AgentList, AgentViewSwitch, type AgentView } from "./agent-list";
import { AgentMap } from "./agent-map";
import { ErrorNotice } from "./error-notice";
import { useAgentEvents, useAgents, useManagedOptions } from "./hooks";
import { ManagedCreateSheet } from "./managed-create-sheet";
import { FirstAgent } from "./team-overview";
import { teamSummary } from "./team";
const NARROW = "(max-width: 839px)";

export function AgentsView() {
  const { data: agents, error, isLoading, isValidating, mutate } = useAgents();
  useAgentEvents();
  const narrow = useMedia(NARROW);
  const [choice, setChoice] = useState<AgentView | null>(null);
  const view: AgentView = choice ?? (narrow ? "list" : "map");
  const [openId, setOpenId] = useState<string | null>(null);
  const onOpen = useCallback((id: string) => setOpenId(id), []);
  const { options: managedOptions } = useManagedOptions();
  const [createOpen, setCreateOpen] = useState(false);

  const opened = agents?.find((a) => a.id === openId) ?? null;
  const onlyOrchestrator = !!agents && agents.every((a) => a.is_orchestrator);

  return (
    <Page width="full">
      <div className="mb-5 flex flex-wrap items-center justify-between gap-x-4 gap-y-3">
        <PageHeader
          title={SURFACES.agentMap}
          ruled={false}
          className="mb-0"
          description={onlyOrchestrator || !agents ? undefined : teamSummary(agents)}
        />
        {!onlyOrchestrator && agents ? (
          <div className="flex max-w-full flex-wrap items-center gap-2 sm:gap-3">
            <AgentViewSwitch value={view} onChange={setChoice} />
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
