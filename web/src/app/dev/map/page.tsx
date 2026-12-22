"use client";

import { ArrowRight, Users } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useState } from "react";

import { buttonVariants } from "@/components/ui/button";
import { Page } from "@/components/ui/page";
import { PageHeader } from "@/components/ui/page-header";
import { Sheet, SheetBody, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { AgentList, AgentViewSwitch, type AgentView } from "@/features/agents/agent-list";
import { AgentLogo } from "@/features/agents/agent-logo";
import { AgentDiagram } from "@/features/agents/agent-map";
import { agents as studio, productTeam, productWork, departments, inFlight } from "@/features/sample/team";

export default function ExampleMap() {
  const params = useSearchParams();
  const product = params.get("team") === "product";
  const agents = product ? productTeam : studio;
  const work = product ? productWork : inFlight;
  const [view, setView] = useState<AgentView>("map");
  const [id, open] = useState<string | null>(() => params.get("agent"));
  const selected = agents.find((a) => a.id === id);
  const manager = agents.find((a) => a.id === selected?.reports_to);
  const reports = agents.filter((a) => a.reports_to === id);
  return (
    <>
      <Page width="full" className="mx-auto max-w-[1920px] py-4 md:py-5">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <PageHeader title="Agent map" className="mb-0" ruled={false}
            description={product ? "Product team · 8 agents" : "Studio team · 5 departments · 17 agents"} />
          <div className="flex flex-wrap items-center gap-3">
            <Link href={product ? "/dev/map" : "/dev/map?team=product"} scroll={false}
              className={buttonVariants({ variant: "secondary", size: "sm" })}>
              <Users aria-hidden="true" /> {product ? "Studio team" : "Product team"}
            </Link>
            <AgentViewSwitch value={view} onChange={setView} />
          </div>
        </div>
        {view === "map" ? (
          <AgentDiagram key={product ? "product" : "studio"} agents={agents} work={work} selectedId={id} onOpen={open}
            departments={product ? undefined : departments} />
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
              {work.has(selected.id) && <p className="mt-4 text-small">{work.get(selected.id)?.title}</p>}
              {[{ label: "Reports to", rows: manager ? [manager] : [] }, { label: "Manages", rows: reports }].map(({ label, rows }) =>
                rows.length ? (
                  <section key={label} className="mt-6 border-t border-rule pt-4">
                    <h3 className="mb-2 text-caption font-medium text-muted-foreground">{label}</h3>
                    {rows.map((agent) => (
                      <button key={agent.id} aria-label={agent.name} className="flex w-full items-center gap-3 rounded-md p-2 text-left hover:bg-surface-muted"
                        onClick={() => open(agent.id)}>
                        <AgentLogo {...agent} size={34} /> {agent.name} <ArrowRight size={15} className="ml-auto" />
                      </button>
                    ))}
                  </section>
                ) : null,
              )}
              {!product && <Link href={`/dev/desk?thread=${threadFor(selected.id)}`}
                className={buttonVariants({ variant: "secondary", className: "mt-6" })}>
                Open group chat <ArrowRight aria-hidden="true" />
              </Link>}
            </SheetBody>
          )}
        </SheetContent>
      </Sheet>
    </>
  );
}

function threadFor(id: string) {
  if (["grok", "outreach", "email", "follow-ups", "replies"].includes(id)) return "sales";
  if (["muse", "trends", "outliers"].includes(id)) return "research";
  if (["captions", "cut", "calendar", "briefing"].includes(id)) return "production";
  return "studio";
}
