"use client";
import { Cable, Ellipsis, SlidersHorizontal } from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { StatusPill } from "@/components/ui/status-pill";
import { useToast } from "@/components/ui/toast";
import { formatDateTime, formatRelative } from "@/lib/format";

import { connectorsApi } from "./api";
import { ConnectorLogo } from "./common";
import { useConnectorsDemo } from "./demo-context";
import { refreshConnectors } from "./hooks";
import { toolAccessSummary } from "./logic";
import type { Connection } from "./types";

interface ConnectedProps {
  connections: Connection[];
  onManage: (connection: Connection) => void;
  onReconnect: (connection: Connection) => void;
  busy: boolean;
}

export function ConnectedTab({ connections, onManage, onReconnect, busy }: ConnectedProps) {
  const { toast } = useToast();
  const demo = useConnectorsDemo();
  const [removing, setRemoving] = useState<Connection | null>(null);

  if (!connections.length) return (
    <p className="flex items-center gap-3 rounded-[10px] border border-dashed border-rule-strong px-4 py-3 text-small text-muted-foreground">
      <Cable aria-hidden="true" className="size-4 shrink-0" /> Connect an app below to give your agents access.
    </p>
  );

  return (
    <>
      <ul className="grid grid-cols-[repeat(auto-fill,minmax(min(100%,18rem),1fr))] gap-3">
        {connections.map((c) => (
          <li key={c.id}>
            <Card className="flex h-full flex-col gap-3 rounded-[12px] p-4">
              <div className="flex items-center gap-3">
                <ConnectorLogo name={c.name} logoUrl={c.logo_url} toolkit={c.toolkit} />
                <div className="min-w-0 flex-1">
                  <h3 className="truncate text-body font-semibold">{c.name}</h3>
                  {!demo && <p className="truncate text-caption text-muted-foreground" title={c.account_label ?? undefined}>{c.account_label ?? "Account not named"}</p>}
                </div>
                <DropdownMenu>
                  <DropdownMenuTrigger render={<Button size="icon-sm" variant="ghost" aria-label={`More actions for ${c.name}`} />}>
                    <Ellipsis aria-hidden="true" />
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="end">
                    {c.status !== "connected" && <DropdownMenuItem disabled={busy} onClick={() => onReconnect(c)}>Reconnect</DropdownMenuItem>}
                    <DropdownMenuItem variant="danger" onClick={() => setRemoving(c)}>Disconnect…</DropdownMenuItem>
                  </DropdownMenuContent>
                </DropdownMenu>
              </div>
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-caption text-muted-foreground">
                <StatusPill status={c.status} />
                <span>{toolAccessSummary(c)}</span>
              </div>
              <div className="mt-auto flex flex-wrap items-center justify-between gap-2">
                <Button size="sm" onClick={() => onManage(c)}><SlidersHorizontal aria-hidden="true" /> Manage tools</Button>
                <span className="text-caption text-muted-foreground" title={c.last_used_at ? formatDateTime(c.last_used_at) : undefined}>
                  {c.last_used_at ? `Used ${formatRelative(c.last_used_at)}` : "Not used yet"}
                </span>
              </div>
            </Card>
          </li>
        ))}
      </ul>
      <ConfirmDialog
        open={removing !== null}
        onOpenChange={(open) => !open && setRemoving(null)}
        title={removing ? `Disconnect ${removing.name}?` : "Disconnect app?"}
        description="Every agent loses access to it straight away. You can connect it again later."
        confirmLabel="Disconnect"
        destructive
        onConfirm={async () => {
          if (!removing) return;
          if (demo) return demo.blocked();
          await connectorsApi.disconnect(removing.id);
          await refreshConnectors();
          toast({ title: `${removing.name} disconnected`, tone: "success" });
        }}
      />
    </>
  );
}
