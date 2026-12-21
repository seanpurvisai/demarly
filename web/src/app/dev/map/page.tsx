"use client";

import { ArrowUpRight } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { BrandMark } from "@/components/shell/brand";
import { ThemeSwitch } from "@/components/theme/theme-switch";
import { buttonVariants } from "@/components/ui/button";
import { Page } from "@/components/ui/page";
import { PageHeader } from "@/components/ui/page-header";
import { Sheet, SheetBody, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { AgentList, AgentViewSwitch, type AgentView } from "@/features/agents/agent-list";
import { AgentLogo } from "@/features/agents/agent-logo";
import { AgentDiagram } from "@/features/agents/agent-map";
import { products } from "@/features/agents/products";
import type { Agent } from "@/features/agents/types";
import { PRODUCT_NAME } from "@/lib/brand";

// A component fixture, separate from the workspace roster. No links, saved positions or real work.
const example = [
  ["demarly", null, "Orchestrator"],
  ["claude_duet", "demarly", "Editorial lead"],
  ["muse", "demarly", "Design lead"],
  ["grok_bot", "demarly", "Research lead"],
  ["chatgpt", "claude_duet", "Copy editor"],
  ["codex", "muse", "Frontend developer"],
  ["antigravity", "muse", "Interaction designer"],
  ["hermes", "grok_bot", "Data analyst"],
] as const;
const work = new Map([["codex", { title: "Building the prototype" }]]);
const agents: Agent[] = example.map(([product, manager, title]) => ({
  id: product, public_id: product, product, name: products[product].label, title, reports_to: manager,
  status: work.has(product) ? "working" : "ready", is_orchestrator: !manager,
  where: product === "hermes" ? "your_machine" : product === "codex" || product === "antigravity" ? "terminal" : "cloud",
  capabilities: "", link_id: null, adapter_type: "mailbox", adapter_config: {}, adapter_capabilities: null,
  position: null, secret_names: [], paused_at: null, last_seen_at: null, created_at: "",
}));

export default function ExampleMap() {
  const [view, setView] = useState<AgentView>("map");
  const [id, open] = useState<string | null>(null);
  const selected = agents.find((a) => a.id === id);
  const manager = agents.find((a) => a.id === selected?.reports_to);
  return (
    <main className="mx-auto max-w-[1560px]">
      <div className="flex h-16 items-center gap-2 border-b border-rule px-4 sm:gap-3 md:px-8">
        <div className="mr-auto inline-flex shrink-0 items-center gap-2 font-brand text-xl">
          <BrandMark size={26} /> <span className="hidden sm:inline">{PRODUCT_NAME}</span>
          <span className="ml-1 rounded-full bg-selected px-2.5 py-1 font-sans text-caption font-medium text-muted-foreground max-[360px]:hidden">Sample team</span>
        </div>
        <div className="hidden w-36 sm:block"><ThemeSwitch /></div>
        <div className="sm:hidden"><ThemeSwitch compact side="bottom" /></div>
        <Link href="/agents" prefetch={false} className={buttonVariants()}>Your agents <ArrowUpRight aria-hidden="true" /></Link>
      </div>
      <Page width="full">
        <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
          <PageHeader title="Agent map" className="mb-0" ruled={false}
            description="Explore a sample team. Changes stay on this page." />
          <AgentViewSwitch value={view} onChange={setView} />
        </div>
        {view === "map" ? (
          <AgentDiagram agents={agents} work={work} selectedId={id} onOpen={open} />
        ) : (
          <AgentList agents={agents} selectedId={id} onOpen={open} />
        )}
      </Page>
      <Sheet open={!!selected} onOpenChange={(visible) => { if (!visible) open(null); }}>
        <SheetContent side="right">
          <SheetHeader>
            <SheetTitle>Sample agent</SheetTitle>
            <SheetDescription>These examples have no live connections.</SheetDescription>
          </SheetHeader>
          {selected && (
            <SheetBody>
              <div className="flex items-center gap-4">
                <AgentLogo {...selected} size={56} />
                <div>
                  <h2 className="text-section">{selected.name}</h2>
                  <p className="text-muted-foreground">{selected.title}</p>
                </div>
              </div>
              <ul className="mt-6 flex flex-col gap-2 border-t border-rule pt-4">
                {manager && <li>Reports to {manager.name}</li>}
                {agents.filter((a) => a.reports_to === id).map((a) => <li key={a.id}>Manages {a.name}</li>)}
                {work.has(selected.id) && <li>{work.get(selected.id)?.title}</li>}
              </ul>
            </SheetBody>
          )}
        </SheetContent>
      </Sheet>
    </main>
  );
}
