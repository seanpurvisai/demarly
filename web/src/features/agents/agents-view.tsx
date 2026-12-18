"use client";
import { List, Network, Plus } from "lucide-react";
import Link from "next/link";
import { useCallback, useState, useSyncExternalStore } from "react";

import { Button } from "@/components/ui/button";
import { AgentLogo } from "./agent-logo";
import type { AgentProduct } from "./products";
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
import { ManagedMark } from "./managed-mark";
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
      <PageHeader
        title={SURFACES.agentMap}
        ruled={false}
        description="Your agents, their reporting lines, and the work moving between them."
        actions={
          <>
            {agents && !onlyOrchestrator ? (
              <div role="group" aria-label="View" className="flex items-center gap-1">
                <Button variant={view === "map" ? "secondary" : "ghost"} size="sm" aria-pressed={view === "map"} onClick={() => setChoice("map")}>
                  <Network size={15} aria-hidden="true" /> Map
                </Button>
                <Button variant={view === "list" ? "secondary" : "ghost"} size="sm" aria-pressed={view === "list"} onClick={() => setChoice("list")}>
                  <List size={15} aria-hidden="true" /> List
                </Button>
              </div>
            ) : null}
            {managedOptions ? (
              <Button variant={onlyOrchestrator ? "secondary" : "primary"} onClick={() => setCreateOpen(true)}>
                <Plus size={15} aria-hidden="true" />Create an agent
              </Button>
            ) : null}
            <Button variant={onlyOrchestrator || managedOptions ? "secondary" : "primary"} render={<Link href="/agents/new" />} nativeButton={false}>
              <Plus size={15} aria-hidden="true" />Connect an agent
            </Button>
          </>
        }
      />

      {error && !agents ? (
        <ErrorNotice error={error} what="agents" onRetry={() => void mutate()} retrying={isValidating} />
      ) : isLoading || !agents ? (
        <div className="flex flex-col gap-3" aria-busy="true">
          <Skeleton className="h-[320px] w-full" />
        </div>
      ) : onlyOrchestrator ? (
        <div className="map-first-run flex min-h-[400px] flex-col items-center justify-center rounded-[14px] border border-rule px-5 py-12 text-center">
          {agents[0] && <button type="button" onClick={() => onOpen(agents[0].id)} className="flex items-center gap-3 rounded-[12px] border border-rule bg-surface px-5 py-3 text-left hover:border-control">
            <AgentLogo {...agents[0]} size={44} />
            <span><strong className="block">{agents[0].name}</strong><span className="text-caption text-muted-foreground">Demarly orchestrator</span></span>
          </button>}
          <span className="h-9 border-l-2 border-dashed border-control" aria-hidden="true" />
          {managedOptions ? <ManagedMark size={72} color="lime" className="mt-3" /> : null}
          <h2 className="mt-4 text-section font-semibold">{managedOptions ? "No agents yet" : "Connect your first agent"}</h2>
          <p className="mt-2 max-w-sm text-small text-muted-foreground">
            {managedOptions
              ? "Create one and it gets its own computer to work on. Or connect an agent you already use. Either way, Demarly can send it work and follow its progress here."
              : "Add an agent you already use. Demarly can then send it work and follow its progress here."}
          </p>
          <div className="my-5 flex max-w-md flex-wrap justify-center gap-2" aria-label="Supported product families">
            {(["claude", "chatgpt", "grok_bot", "muse", "gemini", "cursor", "hermes", "openclaw", "opencode", "custom"] satisfies AgentProduct[]).map((product) =>
              <AgentLogo key={product} product={product} size={34} />)}
          </div>
          <div className="flex flex-col items-center gap-2">
            {managedOptions ? <Button variant="primary" onClick={() => setCreateOpen(true)}>Create an agent</Button> : null}
            <Button variant={managedOptions ? "secondary" : "primary"} render={<Link href="/agents/new" />} nativeButton={false}>Connect an agent</Button>
          </div>
        </div>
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
