"use client";
// The agent emblem (thread node) for the /dev/ui kitchen sink: size ladder, the 32 colours in both
// themes, the logo tiles the app uses, the working pulse, and the rules. Every emblem here is drawn
// by ManagedMark; nothing redraws the shape.
import { Check, X } from "lucide-react";
import type { ReactNode } from "react";

import { StatusPill } from "@/components/ui/status-pill";

import { AgentLogo } from "./agent-logo";
import { EmblemEmpty } from "./emblem-empty";
import { ManagedMark } from "./managed-mark";
import { MANAGED_COLOR_IDS } from "./managed-model";

const LADDER = [16, 20, 24, 32, 48, 64] as const;
const TILES = [26, 36, 48] as const;

const label = (id: string) => id[0].toUpperCase() + id.slice(1);

function Frame({ theme, children }: { theme: "dark" | "light"; children: ReactNode }) {
  return (
    <div data-theme={theme} className="min-w-0 rounded-sm border border-rule bg-background p-5 text-foreground">
      <p className="mb-4 text-caption font-medium text-subtle-foreground">{theme === "dark" ? "Dark (default)" : "Light"}</p>
      {children}
    </div>
  );
}

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="grid gap-3 py-3 md:grid-cols-[10rem_1fr] md:items-center">
      <p className="text-caption font-medium text-subtle-foreground">{label}</p>
      <div className="flex flex-wrap items-end gap-4">{children}</div>
    </div>
  );
}

function Rule({ ok, children }: { ok: boolean; children: ReactNode }) {
  const Icon = ok ? Check : X;
  return (
    <li className="flex items-start gap-2 text-small">
      <Icon aria-hidden="true" className={`mt-0.5 size-4 shrink-0 ${ok ? "text-success" : "text-danger"}`} />
      <span>
        <span className="font-medium">{ok ? "Do" : "Don't"}:</span> {children}
      </span>
    </li>
  );
}

function ThemedSamples({ theme }: { theme: "dark" | "light" }) {
  return (
    <Frame theme={theme}>
      <p className="mb-2 text-caption text-muted-foreground">Size ladder, lime</p>
      <div className="flex flex-wrap items-end gap-4">
        {LADDER.map((size) => (
          <figure key={size} className="flex flex-col items-center gap-1">
            <ManagedMark size={size} color="lime" label={`Agent emblem, ${size}px`} />
            <figcaption className="tabular text-caption text-subtle-foreground">{size}</figcaption>
          </figure>
        ))}
      </div>

      <p className="mt-5 mb-2 text-caption text-muted-foreground">Logo tiles (agent list, map, desk chip, handoff rows)</p>
      <div className="flex flex-wrap items-end gap-4">
        {TILES.map((size) => (
          <figure key={size} className="flex flex-col items-center gap-1">
            <AgentLogo adapter_type="boat_managed" managed={{ state: "ready", model_id: "", color: "lagoon", operation_id: null, error_code: null }} size={size} />
            <figcaption className="tabular text-caption text-subtle-foreground">{size}</figcaption>
          </figure>
        ))}
        <figure className="flex flex-col items-center gap-1">
          <AgentLogo adapter_type="boat_managed" managed={{ state: "ready", model_id: "", color: "lagoon", operation_id: null, error_code: null }} size={18} />
          <figcaption className="tabular text-caption text-subtle-foreground">18, bare</figcaption>
        </figure>
      </div>

      <p className="mt-5 mb-2 text-caption text-muted-foreground">All 32 colours</p>
      <ul className="grid grid-cols-[repeat(auto-fill,minmax(5rem,1fr))] gap-2">
        {MANAGED_COLOR_IDS.map((id) => (
          <li key={id} className="flex flex-col items-center gap-1 rounded-sm border border-rule bg-surface-muted py-2">
            <ManagedMark size={32} color={id} />
            <span className="text-caption">{label(id)}</span>
          </li>
        ))}
      </ul>
    </Frame>
  );
}

export function AgentEmblemShowcase() {
  return (
    <>
      <div className="grid gap-4 lg:grid-cols-2">
        <ThemedSamples theme="dark" />
        <ThemedSamples theme="light" />
      </div>

      <Row label="Working">
        <span className="flex items-center gap-3">
          <AgentLogo adapter_type="boat_managed" managed={{ state: "ready", model_id: "", color: "jade", operation_id: null, error_code: null }} size={36} working />
          <StatusPill status="working" />
        </span>
        <span className="text-small text-muted-foreground">Only the node square pulses (1.6s, --ease). Off under reduced motion. Always beside a status word.</span>
      </Row>

      <Row label="Empty state">
        <div className="w-full rounded-sm border border-rule">
          <EmblemEmpty title="No agents yet" description="Create one and it gets its own computer to work on." />
        </div>
      </Row>

      <div className="grid gap-6 py-3 md:grid-cols-2">
        <ul className="flex flex-col gap-2">
          <Rule ok>Draw it with ManagedMark only. Fills only, on a 100-unit grid.</Rule>
          <Rule ok>Colour it from the 32 managed colours. Lime is the default.</Rule>
          <Rule ok>Keep it 16px or larger, with 12.5% clear space on every side. Below 20px, use a plain ground.</Rule>
          <Rule ok>Pair it with a word or glyph for status. Colour alone never says anything.</Rule>
          <Rule ok>Keep the woven D as the company and product mark. The thread node marks an agent.</Rule>
        </ul>
        <ul className="flex flex-col gap-2">
          <Rule ok={false}>Rotate, stretch, outline or animate the shape. Only the node may pulse, and only while working.</Rule>
          <Rule ok={false}>Add a mouth or limbs, or use round or pill eyes. The slot eyes are the signature.</Rule>
          <Rule ok={false}>Put it on a gradient or a busy background, or add shadows or 3D.</Rule>
          <Rule ok={false}>Put its face on a product, connector or third-party logo.</Rule>
        </ul>
      </div>
      <Row label="Don't, shown">
        <figure className="flex flex-col items-center gap-1">
          <ManagedMark size={40} color="lime" className="rotate-12" />
          <figcaption className="text-caption text-subtle-foreground">Rotated</figcaption>
        </figure>
        <figure className="flex flex-col items-center gap-1">
          <ManagedMark size={40} color="lime" className="scale-x-150" />
          <figcaption className="text-caption text-subtle-foreground">Stretched</figcaption>
        </figure>
        <figure className="flex flex-col items-center gap-1">
          <span className="rounded-sm bg-linear-to-br from-[var(--managed-coral)] to-[var(--managed-cobalt)] p-1">
            <ManagedMark size={32} color="lime" />
          </span>
          <figcaption className="text-caption text-subtle-foreground">On a gradient</figcaption>
        </figure>
      </Row>
    </>
  );
}
