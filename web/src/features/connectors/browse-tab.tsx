"use client";
import { Check, FlaskConical, KeyRound, ListFilter, Plus, Search } from "lucide-react";
import { useMemo, useState, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Dialog, DialogClose, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { EmptyState } from "@/components/ui/empty-state";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { SkeletonRows } from "@/components/ui/skeleton";

import { ConnectorLogo, LoadError } from "./common";
import { ConnectedTab } from "./connected-tab";
import { useConnect, useConnections, useProvider, useToolkits } from "./hooks";
import { filterToolkits, groupToolkits, normalizeCategories } from "./logic";
import { ToolsDialog } from "./tools-dialog";
import type { Connection, Toolkit } from "./types";

const samples = "Built-in apps";
const all = "";
const sectionId = (name: string) => `connector-section-${name}`;

function LibrarySection({ name, count, children }: { name: string; count?: number; children: ReactNode }) {
  return (
    <section id={sectionId(name)} aria-label={name} className="scroll-mt-16">
      <div className="mb-3 flex items-center gap-2.5">
        <h2 className="font-sans text-section font-semibold tracking-tight">{name}</h2>
        {count !== undefined && <span className="tabular rounded-[6px] bg-surface-muted px-2 py-0.5 text-caption text-muted-foreground">{count}</span>}
      </div>
      {children}
    </section>
  );
}

function AppCard({ app, connection, busyKey, onConnect, onManage, onSetup }: {
  app: Toolkit;
  connection?: Connection;
  busyKey: string | null;
  onConnect: (key: string, name: string) => void;
  onManage: (connection: Connection) => void;
  onSetup: (app: Toolkit) => void;
}) {
  return (
    <Card className="flex h-full flex-col items-start rounded-[12px] p-4 max-sm:p-3 hover:border-rule-strong motion-safe:transition-[transform,border-color] motion-safe:hover:-translate-y-0.5">
      <div className="flex w-full items-center gap-3">
        <ConnectorLogo name={app.name} logoUrl={app.logo_url} toolkit={app.key} />
        <h3 className="min-w-0 text-body leading-tight font-semibold">{app.name}</h3>
      </div>
      <p className="mt-3 mb-4 line-clamp-2 text-small leading-snug text-muted-foreground max-sm:mt-2 max-sm:mb-2 max-sm:line-clamp-1" title={app.description}>{app.description}</p>
      {connection?.status === "connected" ? (
        <Button size="sm" variant="ghost" className="mt-auto text-accent" aria-label={`Manage ${app.name}`} onClick={() => onManage(connection)}>
          <Check aria-hidden="true" /> Connected
        </Button>
      ) : app.available ? (
        <Button size="sm" className="mt-auto" disabled={busyKey !== null} pending={busyKey === app.key}
          aria-label={`${connection ? "Reconnect" : "Connect"} ${app.name}`} onClick={() => onConnect(app.key, app.name)}>
          <Plus aria-hidden="true" /> {connection ? "Reconnect" : "Connect"}
        </Button>
      ) : (
        <button type="button" className="mt-auto inline-flex min-h-7 items-center gap-1.5 rounded-[5px] text-left text-caption text-muted-foreground hover:text-accent hover:underline"
          aria-label={`Add a Composio key to connect ${app.name}`} onClick={() => onSetup(app)}>
          <KeyRound aria-hidden="true" className="size-3.5 shrink-0" /> Add a Composio key to connect
        </button>
      )}
    </Card>
  );
}

export function BrowseTab({ initialQuery = "" }: { initialQuery?: string }) {
  const [query, setQuery] = useState(initialQuery);
  const [category, setCategory] = useState(all);
  const [setup, setSetup] = useState<Toolkit | null>(null);
  const [managing, setManaging] = useState<Connection | null>(null);
  const directory = useToolkits("");
  const accounts = useConnections();
  const { data: provider } = useProvider();
  const { connect, busyKey } = useConnect();
  const sampleMode = provider?.name === "fake";
  const apps = useMemo(() => normalizeCategories(directory.data ?? []).map((app) =>
    sampleMode && app.available ? { ...app, category: samples } : app
  ), [directory.data, sampleMode]);
  const categories = useMemo(() => groupToolkits(apps), [apps]);
  const matches = useMemo(() => filterToolkits(apps, query, category), [apps, category, query]);
  const groups = useMemo(() => groupToolkits(matches), [matches]);
  const isFiltered = Boolean(query.trim() || category);
  const popular = isFiltered ? [] : apps.filter((app) => app.featured);
  const connections = accounts.data ?? [];
  const byId = new Map(connections.map((connection) => [connection.id, connection]));
  const matchingIds = new Set(matches.map((app) => app.connection_id));
  const visibleConnections = isFiltered ? connections.filter((c) => matchingIds.has(c.id)) : connections;
  const showConnected = !isFiltered || visibleConnections.length > 0;
  const jumps = [
    ...(showConnected ? [{ name: "Connected", count: visibleConnections.length }] : []),
    ...(popular.length ? [{ name: "Popular", count: popular.length }] : []),
    ...groups.map((group) => ({ name: group.category, count: group.toolkits.length })),
  ];

  const cards = (items: Toolkit[]) => (
    <ul className="grid grid-cols-[repeat(auto-fill,minmax(min(100%,15rem),1fr))] gap-3 max-sm:gap-2">
      {items.map((app) => (
        <li key={app.key}>
          <AppCard app={app} connection={app.connection_id ? byId.get(app.connection_id) : undefined} busyKey={busyKey}
            onConnect={connect} onManage={setManaging} onSetup={setSetup} />
        </li>
      ))}
    </ul>
  );

  return (
    <div className="min-w-0">
      <div className="flex items-center gap-2">
        <div className="relative min-w-0 flex-1">
          <Search className="pointer-events-none absolute top-1/2 left-4 size-5 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
          <Input type="search" value={query} onChange={(e) => setQuery(e.target.value)} aria-label="Search apps"
            placeholder="Search apps by name or task…"
            className="h-12 rounded-[10px] pl-12 text-body" />
        </div>
        <Select value={category} onValueChange={(value) => setCategory(value ?? all)}>
          <SelectTrigger aria-label={category ? `Filter by category, ${category}` : "Filter by category"} className="h-12 w-auto min-w-0 max-w-[48%] rounded-[10px]">
            <ListFilter className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
            <SelectValue className={category ? "truncate" : "max-sm:sr-only"}>{category || "All categories"}</SelectValue>
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={all}>All categories</SelectItem>
            {categories.map((group) => <SelectItem key={group.category} value={group.category}>{group.category}</SelectItem>)}
          </SelectContent>
        </Select>
      </div>

      {sampleMode && (
        <div className="mt-3 flex items-baseline gap-2 text-small text-muted-foreground">
          <FlaskConical aria-hidden="true" className="relative top-0.5 size-4 shrink-0" />
          <p><strong className="font-semibold text-foreground">Built-in apps.</strong> Four local apps with made-up data. Add a Composio key for real accounts.{" "}
            <button className="rounded-[4px] font-semibold text-accent hover:underline" onClick={() => { setQuery(""); setCategory(samples); }}>View apps</button>
          </p>
        </div>
      )}

      {jumps.length > 1 && (
        <nav aria-label="Jump to a section" className="sticky top-0 z-20 mt-3 flex items-center gap-2 overflow-x-auto bg-background py-3 [scrollbar-width:none] [mask-image:linear-gradient(to_right,black_calc(100%-48px),transparent)]">
          {jumps.map(({ name, count }) => (
            <a key={name} href={`#${encodeURIComponent(sectionId(name))}`}
              className="inline-flex shrink-0 items-center gap-2 rounded-full border border-rule bg-surface px-3 py-1.5 text-caption font-medium hover:border-control hover:bg-hover">
              {name}<span className="tabular text-muted-foreground">{count}</span>
            </a>
          ))}
        </nav>
      )}

      <div className="mt-4 grid gap-8">
        {directory.error && <LoadError error={directory.error} what="Apps" onRetry={() => void directory.mutate()} />}
        {directory.isLoading && !directory.data && <SkeletonRows rows={5} />}
        {accounts.error && <LoadError error={accounts.error} what="Connections" onRetry={() => void accounts.mutate()} />}
        {showConnected && accounts.data && (
          <LibrarySection name="Connected" count={visibleConnections.length}>
            <ConnectedTab connections={visibleConnections} onManage={setManaging} busy={busyKey !== null} onReconnect={(c) => void connect(c.toolkit, c.name)} />
          </LibrarySection>
        )}
        {popular.length > 0 && <LibrarySection name="Popular" count={popular.length}>{cards(popular)}</LibrarySection>}
        {groups.map((group) => (
          <LibrarySection name={group.category} count={group.toolkits.length} key={group.category}>{cards(group.toolkits)}</LibrarySection>
        ))}
        {directory.data && !matches.length && <EmptyState title="No matching apps" description="Try another name, task or category."
          action={<Button onClick={() => { setQuery(""); setCategory(all); }}>Clear filters</Button>} />}
      </div>

      <ToolsDialog connection={managing} open={managing !== null} onOpenChange={(open) => !open && setManaging(null)} />
      <Dialog open={setup !== null} onOpenChange={(open) => !open && setSetup(null)}>
        <DialogContent size="sm">
          <DialogHeader>
            {setup && <ConnectorLogo name={setup.name} logoUrl={setup.logo_url} toolkit={setup.key} />}
            <DialogTitle>Connect {setup?.name}</DialogTitle>
            <DialogDescription>Set <code>COMPOSIO_API_KEY</code> to a development key in your local <code>.env</code> file, then restart the API. See <code>.env.example</code> for the setting.</DialogDescription>
          </DialogHeader>
          <DialogFooter><DialogClose render={<Button />}>Done</DialogClose></DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
