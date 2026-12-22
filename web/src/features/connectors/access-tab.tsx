"use client";
import { BookOpen, Eye, Minus, Pencil, SlidersHorizontal, type LucideIcon } from "lucide-react";
import Link from "next/link";
import { useMemo, useState, type KeyboardEvent } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogClose, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { EmptyState } from "@/components/ui/empty-state";
import { Notice } from "@/components/ui/notice";
import { SkeletonRows } from "@/components/ui/skeleton";
import { StatusPill } from "@/components/ui/status-pill";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { useToast } from "@/components/ui/toast";
import { cn } from "@/lib/utils";

import { connectorsApi } from "./api";
import { ConnectorLogo, errorMessage, LoadError } from "./common";
import { useConnectorsDemo } from "./demo-context";
import { refreshConnectors, useConnectionTools, useConnections, useGrants, useLinks } from "./hooks";
import { grantCapNote, grantCell, grantModeOptions, indexGrants, KNOWLEDGE_KEY, resolveGrant, writePolicyLabel } from "./logic";
import { ToolPicker } from "./tool-picker";
import type { AgentLink, Connection, Grant, GrantMode, GrantResource } from "./types";

const MODE_GLYPH: Record<GrantMode, LucideIcon> = {
  none: Minus,
  read: Eye,
  read_write: Pencil,
  custom: SlidersHorizontal,
  propose: Pencil,
};

/**
 * Every write needs approval for now, so there is nothing to choose. A link saved earlier with `allow` still
 * says so, and can be moved to approval from here.
 */
function WritePolicyNote({ link, onSwitched }: { link: AgentLink; onSwitched: () => void }) {
  const { toast } = useToast();
  const demo = useConnectorsDemo();
  const [busy, setBusy] = useState(false);
  if (link.write_policy !== "allow") {
    return <p className="mt-0.5 text-caption text-muted-foreground">{writePolicyLabel(link.write_policy)}.</p>;
  }
  const switchToApproval = async () => {
    if (demo) return demo.blocked();
    setBusy(true);
    try {
      await connectorsApi.requireApproval(link.id);
      onSwitched();
      toast({ title: `${link.label}: writes now wait for your approval`, tone: "success" });
    } catch (err) {
      toast({ title: "Could not change the write policy", description: errorMessage(err), tone: "danger" });
    } finally {
      setBusy(false);
    }
  };
  return (
    <p className="mt-0.5 flex flex-wrap items-center gap-x-2 text-caption text-muted-foreground">
      <span>{writePolicyLabel(link.write_policy)}.</span>
      <Button variant="ghost" size="sm" onClick={() => void switchToApproval()} pending={busy}>
        Require approval
      </Button>
    </p>
  );
}

type Editing = { link: AgentLink; type: GrantResource; key: string; name: string; grant: Grant; connection?: Connection };

export function AccessTab() {
  const links = useLinks();
  const connections = useConnections();
  const grants = useGrants();
  const [editing, setEditing] = useState<Editing | null>(null);

  const index = useMemo(() => indexGrants(grants.data ?? []), [grants.data]);
  const visibleLinks = useMemo(() => (links.data ?? []).filter((l) => l.status !== "revoked"), [links.data]);
  const columns = useMemo(
    () => (connections.data ?? []).filter((c) => c.status === "connected" || c.status === "needs_sign_in"),
    [connections.data],
  );

  const loading = (links.isLoading && !links.data) || (connections.isLoading && !connections.data) || (grants.isLoading && !grants.data);
  const firstError = links.error ?? connections.error ?? grants.error;

  // Arrow keys move between cells; Home and End jump to the row's ends.
  const onGridKey = (e: KeyboardEvent<HTMLTableElement>) => {
    const el = (e.target as HTMLElement).closest<HTMLElement>("[data-cell]");
    if (!el) return;
    const r = Number(el.dataset.r);
    const c = Number(el.dataset.c);
    let nr = r;
    let nc = c;
    if (e.key === "ArrowRight") nc = c + 1;
    else if (e.key === "ArrowLeft") nc = c - 1;
    else if (e.key === "ArrowDown") nr = r + 1;
    else if (e.key === "ArrowUp") nr = r - 1;
    else if (e.key === "Home") nc = 0;
    else if (e.key === "End") nc = 9999;
    else return;
    e.preventDefault();
    const row = e.currentTarget.querySelectorAll<HTMLElement>(`[data-cell][data-r="${nr}"]`);
    if (row.length === 0) return;
    const target = Array.from(row).find((x) => Number(x.dataset.c) === nc) ?? (nc > c ? row[row.length - 1] : row[0]);
    target?.focus();
  };

  return (
    <div className="flex flex-col gap-4 rounded-[12px] border border-rule bg-surface p-4 sm:p-5">
      <p className="max-w-[48rem] text-small text-muted-foreground">
        Access is per account: every assistant on an account can use what that account&apos;s link is granted. Pick a cell to change it.
      </p>

      {firstError ? (
        <LoadError
          error={firstError}
          what="Access"
          onRetry={() => {
            void links.mutate();
            void connections.mutate();
            void grants.mutate();
          }}
        />
      ) : null}
      {loading && !firstError ? <SkeletonRows rows={4} /> : null}

      {!firstError && !loading && visibleLinks.length === 0 ? (
        <EmptyState
          size="inline"
          title="No linked accounts yet"
          description="Access is granted to a link, an outside account or host that your agents sit behind. Connect an agent first."
          action={
            <Button render={<Link href="/agents/new" />} nativeButton={false}>
              Connect an agent
            </Button>
          }
        />
      ) : null}

      {!firstError && !loading && visibleLinks.length > 0 ? (
        <>
          {columns.length === 0 ? (
            <Notice title="No apps are connected yet.">Only the Knowledge column is available until you connect one.</Notice>
          ) : null}
          <Table aria-label="Access by account and connector" className="min-w-[40rem]" onKeyDown={onGridKey}>
            <TableHeader>
              <TableRow>
                <TableHead className="sticky left-0 z-10 min-w-36 bg-surface sm:min-w-56">Account</TableHead>
                {columns.map((c) => (
                  <TableHead key={c.id} className="min-w-36">
                    <span className="flex items-center gap-2">
                      <ConnectorLogo name={c.name} logoUrl={c.logo_url} toolkit={c.toolkit} className="size-6" />
                      <span className="min-w-0">
                        <span className="block truncate text-small text-foreground">{c.name}</span>
                        {c.status !== "connected" ? <StatusPill status={c.status} variant="plain" className="text-caption" /> : null}
                      </span>
                    </span>
                  </TableHead>
                ))}
                <TableHead className="min-w-36">
                  <span className="flex items-center gap-2 text-small text-foreground">
                    <BookOpen className="size-4" aria-hidden="true" /> Knowledge
                  </span>
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {visibleLinks.map((link, r) => (
                <TableRow key={link.id}>
                  <TableCell className="sticky left-0 z-10 bg-surface py-2 align-top">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-semibold">{link.label}</span>
                      <Badge>{link.kind}</Badge>
                      {link.status !== "active" ? <StatusPill status={link.status === "pending" ? "pending" : "paused"} variant="plain" /> : null}
                    </div>
                    <WritePolicyNote link={link} onSwitched={() => void links.mutate()} />
                  </TableCell>
                  {columns.map((c, ci) => (
                    <TableCell key={c.id} className="p-0">
                      <Cell
                        grant={resolveGrant(index, link, "connector", c.toolkit)}
                        r={r}
                        c={ci}
                        label={`${link.label}, ${c.name}`}
                        onOpen={(grant) => setEditing({ link, type: "connector", key: c.toolkit, name: c.name, grant, connection: c })}
                      />
                    </TableCell>
                  ))}
                  <TableCell className="p-0">
                    <Cell
                      grant={resolveGrant(index, link, "knowledge", KNOWLEDGE_KEY)}
                      r={r}
                      c={columns.length}
                      label={`${link.label}, Knowledge`}
                      onOpen={(grant) => setEditing({ link, type: "knowledge", key: KNOWLEDGE_KEY, name: "Knowledge", grant })}
                    />
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          <p className="text-caption text-muted-foreground">
            Dashed cells show the default, which applies until you set one. Solid cells are settings you chose.
          </p>
        </>
      ) : null}

      {editing ? <GrantEditor key={`${editing.link.id}|${editing.type}|${editing.key}`} editing={editing} onClose={() => setEditing(null)} /> : null}
    </div>
  );
}

function Cell({
  grant,
  r,
  c,
  label,
  onOpen,
}: {
  grant: Grant;
  r: number;
  c: number;
  label: string;
  onOpen: (grant: Grant) => void;
}) {
  const cell = grantCell(grant);
  const Glyph = MODE_GLYPH[cell.mode] ?? Minus;
  return (
    <button
      type="button"
      data-cell
      data-r={r}
      data-c={c}
      onClick={() => onOpen(grant)}
      aria-label={`${label}: ${cell.label}${cell.isDefault ? " (default)" : ""}. Change access.`}
      className={cn(
        "flex h-10 w-full items-center gap-2 px-3 text-left text-small hover:bg-hover focus-visible:outline-offset-[-2px]",
        cell.isDefault
          ? "border-b border-dashed border-control text-muted-foreground"
          : "border-b border-solid border-transparent font-semibold text-foreground",
      )}
    >
      <Glyph className="size-3.5 shrink-0" aria-hidden="true" />
      <span className="truncate">{cell.label}</span>
    </button>
  );
}

function GrantEditor({ editing, onClose }: { editing: Editing; onClose: () => void }) {
  const { toast } = useToast();
  const demo = useConnectorsDemo();
  const { link, type, key, name, grant, connection } = editing;
  const [mode, setMode] = useState<GrantMode>(grant.mode);
  const [picked, setPicked] = useState<Set<string>>(() => new Set(grant.tools ?? []));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { data: tools, error: toolsError, isLoading: toolsLoading } = useConnectionTools(
    type === "connector" && mode === "custom" && connection ? connection.id : null,
  );

  const options = grantModeOptions(type);
  const note = type === "connector" ? grantCapNote(connection, mode) : null;
  const locked = useMemo(() => new Set((tools ?? []).filter((t) => !t.enabled).map((t) => t.slug)), [tools]);
  const customCount = [...picked].filter((s) => !locked.has(s)).length;
  const unchanged = grant.explicit && mode === grant.mode && (mode !== "custom" || sameSet(picked, grant.tools ?? []));
  const cannotSave = saving || (mode === "custom" && (customCount === 0 || !tools)) || unchanged;

  const save = async () => {
    if (demo) return demo.blocked();
    if (cannotSave) return;
    setSaving(true);
    setError(null);
    try {
      const usable = [...picked].filter((s) => !locked.has(s));
      await connectorsApi.setGrant({
        link_id: link.id,
        resource_type: type,
        resource_key: key,
        mode,
        ...(mode === "custom" ? { tools: usable } : {}),
      });
      await refreshConnectors();
      toast({ title: `${link.label}: ${name} access saved`, tone: "success" });
      onClose();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open onOpenChange={(o) => !o && !saving && onClose()}>
      <DialogContent size={mode === "custom" ? "lg" : "md"}>
        <DialogHeader>
          <DialogTitle>
            {link.label}: {name}
          </DialogTitle>
          <DialogDescription>
            {grant.explicit ? "You set this access yourself." : "This is the default. Saving makes it a setting you chose."}{" "}
            {type === "connector" ? writePolicyLabel(link.write_policy) + "." : null}
          </DialogDescription>
        </DialogHeader>

        <fieldset className="flex flex-col gap-2" disabled={saving}>
          <legend className="mb-1 text-small font-semibold">Access</legend>
          {options.map((o) => (
            <label
              key={o.value}
              className="flex cursor-pointer items-start gap-2 rounded-[9px] border border-control bg-surface p-3 has-checked:border-primary has-checked:bg-selected"
            >
              <input
                type="radio"
                name="grant-mode"
                value={o.value}
                checked={mode === o.value}
                onChange={() => setMode(o.value)}
                className="mt-1 accent-primary"
              />
              <span>
                <span className="block text-small font-semibold">{o.label}</span>
                <span className="block text-caption text-muted-foreground">{o.blurb}</span>
              </span>
            </label>
          ))}
        </fieldset>

        {note ? <Notice tone="attention" title={note} /> : null}

        {mode === "custom" && type === "connector" ? (
          <div className="max-h-[40vh] overflow-y-auto pr-1">
            {toolsError ? <LoadError error={toolsError} what="Tools" /> : null}
            {toolsLoading && !tools ? <SkeletonRows rows={4} /> : null}
            {tools ? <ToolPicker tools={tools} on={picked} locked={locked} editable onChange={setPicked} /> : null}
          </div>
        ) : null}

        {error ? <Notice tone="danger" title="Could not save access." live>{error}</Notice> : null}

        <DialogFooter>
          <DialogClose render={<Button variant="secondary" />} disabled={saving}>
            Cancel
          </DialogClose>
          <Button variant="primary" pending={saving} disabled={cannotSave} onClick={save}>
            Save access
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function sameSet(a: ReadonlySet<string>, b: readonly string[]): boolean {
  return a.size === b.length && b.every((x) => a.has(x));
}
