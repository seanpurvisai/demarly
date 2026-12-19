import { ArrowRight, Plus } from "lucide-react";
import Link from "next/link";

import { Button, buttonVariants } from "@/components/ui/button";
import { AgentLogo } from "./agent-logo";
import type { Agent } from "./types";
import { TILES } from "./wizard/connect-model";

// Keep the first map small. Only offer shortcuts that the connect wizard actually supports.
const suggested = ["openai_dot", "claude_duet", "grok_bot", "muse", "hermes"];
const shortcuts = TILES.filter((tile) => suggested.includes(tile.product));

export function FirstAgent({ orchestrator, onOpen, onCreate }: {
  orchestrator?: Agent;
  onOpen: (id: string) => void;
  onCreate?: () => void;
}) {
  return (
    <section aria-label="Build your team" className="map-first-run flex min-h-[440px] flex-col items-center justify-center rounded-2xl border border-rule px-4 py-10 text-center sm:py-16">
      {orchestrator ? (
        <>
          <button type="button" onClick={() => onOpen(orchestrator.id)} className="flex max-w-full items-center gap-3 rounded-2xl border border-accent/40 bg-surface px-4 py-3 text-left shadow-sm hover:bg-raised">
            <AgentLogo {...orchestrator} size={48} />
            <span className="min-w-0">
              <strong className="block truncate">{orchestrator.name}</strong>
              <span className="text-caption text-muted-foreground">Demarly orchestrator</span>
            </span>
          </button>
          <span className="h-9 border-l border-dashed border-control" aria-hidden="true" />
        </>
      ) : null}
      <h2 className="text-section font-semibold">Connect your first agent</h2>
      <p className="mt-1 max-w-sm text-small text-muted-foreground">
        {orchestrator ? `Choose an agent for ${orchestrator.name} to send work to.` : "Choose an agent you already use."}
      </p>
      <ul aria-label="Quick connections" className="my-6 flex max-w-[22rem] flex-wrap justify-center gap-2 md:max-w-full">
        {shortcuts.map((tile) => (
          <li key={tile.product}>
            <Link href={`/agents/new?agent=${tile.product}`} aria-label={`Connect ${tile.name}${tile.experimental ? " (experimental)" : tile.product === "hermes" ? " on your server" : ""}`}
              className="flex w-[6.25rem] flex-col items-center gap-2 rounded-xl p-2 text-caption font-medium hover:bg-hover focus-visible:bg-hover">
              <AgentLogo product={tile.product} size={54} />
              {tile.name}
              {tile.product === "hermes" ? <span className="-mt-2 text-caption text-muted-foreground">Your server</span> : null}
              {tile.experimental ? <span className="-mt-2 text-caption text-attention">Experimental</span> : null}
            </Link>
          </li>
        ))}
      </ul>
      <div className="flex flex-wrap items-center justify-center gap-2">
        <Link className={buttonVariants({ variant: "primary" })} href="/agents/new">
          All connections <ArrowRight size={15} aria-hidden="true" />
        </Link>
        {onCreate ? <Button variant="secondary" onClick={onCreate}><Plus size={15} aria-hidden="true" />Create an agent</Button> : null}
      </div>
    </section>
  );
}
