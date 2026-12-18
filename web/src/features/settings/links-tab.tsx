"use client";
import Link from "next/link";
import { useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { Sheet, SheetBody, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { SkeletonRows } from "@/components/ui/skeleton";
import { StatusPill } from "@/components/ui/status-pill";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatRelative } from "@/lib/format";

import { kindInfo, linkStatusPill, plural } from "@/features/agents/contract";
import { ErrorNotice } from "@/features/agents/error-notice";
import { useLinks } from "@/features/agents/hooks";
import { AgentLogo } from "@/features/agents/agent-logo";
import { Panel } from "@/components/ui/card";

import { BridgeKindLogos } from "@/features/bridge/enroll-steps";
import { useBridgeLinks } from "@/features/bridge/hooks";
import { BRIDGE_STATE_PILL, bridgeState } from "@/features/bridge/logic";

import { LinkPanel } from "./link-panel";

export function LinksTab() {
  const { data: links, error, isLoading, isValidating, mutate } = useLinks();
  // Bridge links also carry a live connection state; poll it only when there is one to show.
  const hasBridge = !!links?.some((l) => l.kind === "bridge");
  const { data: bridge } = useBridgeLinks(hasBridge ? 15_000 : undefined);
  const [openId, setOpenId] = useState<string | null>(null);
  const opened = links?.find((l) => l.id === openId);

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <p className="max-w-[40rem] text-small text-muted-foreground">
          A link is one connection from an outside account or host. Access is granted to the link, so every agent behind it shares it. Tokens are what an assistant presents to use a link.
        </p>
        <Button render={<Link href="/agents/new" />} nativeButton={false}>
          Connect an agent
        </Button>
      </div>

      {error && !links ? (
        <ErrorNotice error={error} what="links" onRetry={() => void mutate()} retrying={isValidating} />
      ) : isLoading || !links ? (
        <SkeletonRows rows={4} />
      ) : links.length === 0 ? (
        <EmptyState
          size="inline"
          title="No links yet"
          description="A link appears here when you connect an agent. It holds the scopes and tokens for that account."
        />
      ) : (
        <Panel className="overflow-hidden">
        <Table aria-label="Links">
          <TableHeader>
            <TableRow>
              <TableHead>Link</TableHead>
              <TableHead>Status</TableHead>
              <TableHead className="hidden md:table-cell">Scopes</TableHead>
              <TableHead className="hidden sm:table-cell">Agents</TableHead>
              <TableHead>Last seen</TableHead>
              <TableHead>
                <span className="sr-only">Actions</span>
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {links.map((l) => {
              const live = l.kind === "bridge" ? bridge?.links.find((b) => b.id === l.id) : undefined;
              const pill = live ? BRIDGE_STATE_PILL[bridgeState(live)] : linkStatusPill(l.status);
              return (
                <TableRow key={l.id} interactive selected={l.id === openId} onClick={() => setOpenId(l.id)}>
                  <TableCell>
                    <span className="flex items-center gap-3">
                      {l.kind === "bridge" ? <BridgeKindLogos size={28} overlap /> : <AgentLogo link_kind={l.kind} size={28} />}
                      <span className="min-w-0">
                        <span className="block max-w-56 truncate font-semibold">{l.label}</span>
                        <span className="block text-caption font-normal text-muted-foreground">
                          {kindInfo(l.kind).name}
                          {l.auth_mode === "oauth" ? " · sign-in" : ""}
                        </span>
                      </span>
                    </span>
                  </TableCell>
                  <TableCell>
                    <StatusPill status={pill.status} label={pill.label} variant="plain" />
                  </TableCell>
                  <TableCell className="hidden md:table-cell">
                    <span className="flex flex-wrap gap-1">
                      {l.scopes.slice(0, 2).map((s) => (
                        <Badge key={s}>{s}</Badge>
                      ))}
                      {l.scopes.length > 2 ? <Badge title={l.scopes.join(", ")}>+{l.scopes.length - 2}</Badge> : null}
                      {l.scopes.length === 0 ? <span className="text-muted-foreground">None</span> : null}
                    </span>
                  </TableCell>
                  <TableCell className="hidden text-muted-foreground sm:table-cell">{plural(l.agent_count, "agent")}</TableCell>
                  <TableCell className="text-muted-foreground" title={l.last_seen_at ?? undefined}>
                    {l.last_seen_at ? formatRelative(l.last_seen_at) : "Never"}
                  </TableCell>
                  <TableCell className="text-right">
                    <Button
                      variant="ghost"
                      size="sm"
                      aria-label={`Manage ${l.label}`}
                      onClick={(e) => {
                        e.stopPropagation();
                        setOpenId(l.id);
                      }}
                    >
                      Manage
                    </Button>
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
        </Panel>
      )}

      <Sheet open={!!openId} onOpenChange={(o) => !o && setOpenId(null)}>
        <SheetContent side="right" className="w-[min(36rem,100%)]">
          <SheetHeader>
            <SheetTitle>
              <span className="flex items-center gap-3">
                {opened?.kind === "bridge" ? <BridgeKindLogos size={30} overlap /> : opened ? <AgentLogo link_kind={opened.kind} size={30} /> : null}
                {opened?.label ?? "Link"}
              </span>
            </SheetTitle>
            <SheetDescription>
              {opened?.kind === "bridge"
                ? "Connection state, the agents found on this computer, scopes and signed-in apps."
                : "Scopes, write policy, wake, tokens and signed-in apps for this connection."}
            </SheetDescription>
          </SheetHeader>
          <SheetBody>{openId ? <LinkPanel linkId={openId} onGone={() => setOpenId(null)} /> : null}</SheetBody>
        </SheetContent>
      </Sheet>
    </div>
  );
}
