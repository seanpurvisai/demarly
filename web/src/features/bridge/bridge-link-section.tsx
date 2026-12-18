"use client";
// The bridge part of a link's detail sheet (Settings) and of a bridge agent's detail page.
import Link from "next/link";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Notice } from "@/components/ui/notice";
import { SectionSlug } from "@/components/ui/section-slug";
import { Skeleton } from "@/components/ui/skeleton";
import { useToast } from "@/components/ui/toast";

import { ErrorNotice } from "@/features/agents/error-notice";
import { useAgents } from "@/features/agents/hooks";

import { bridgeApi } from "./api";
import { BridgeLastSeen, BridgeStatePill, HarnessList } from "./bridge-status";
import { useBridgeLinks, useRefreshBridge } from "./hooks";
import { bridgeState } from "./logic";
import type { BridgeLink } from "./types";

/** Polls every 10 s: the API publishes no event when a bridge connects or drops. */
export function useBridgeLink(linkId: string | null) {
  const res = useBridgeLinks(10_000);
  const link = linkId ? res.data?.links.find((l) => l.id === linkId) : undefined;
  return { ...res, link };
}

/** Connection state, last seen, agents found, and revoke. For a link of kind "bridge". */
export function BridgeLinkSection({ linkId, onRevoked }: { linkId: string; onRevoked?: () => void }) {
  const { link, data, error, isLoading, mutate } = useBridgeLink(linkId);
  const { data: agents } = useAgents();
  if (error && !data) return <ErrorNotice error={error} what="the bridge state" onRetry={() => void mutate()} />;
  if (isLoading || !data) return <Skeleton className="h-24 w-full" />;
  if (!link) return <Notice title="No bridge record for this link">It may have been made before the bridge existed, or removed.</Notice>;
  const state = bridgeState(link);
  return (
    <section className="flex flex-col gap-4" aria-label="Bridge on this computer">
      <SectionSlug>Bridge</SectionSlug>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <BridgeStatePill link={link} />
        <BridgeLastSeen link={link} />
      </div>
      <p className="text-small text-muted-foreground">
        {state === "connected"
          ? "The bridge is running on this computer and can take handoffs."
          : state === "offline"
            ? "The bridge is not running, so handoffs wait. Start it with npm.cmd start -- start in the bridge folder."
            : state === "not_enrolled"
              ? "No bridge has enrolled with this link. Codes last 10 minutes; connect again from Agents to get a new one."
              : state === "revoked"
                ? "This link was revoked. The bridge that used it can no longer connect."
                : "This link is disabled. The bridge cannot connect until you enable it."}
      </p>
      {link.harnesses.length ? (
        <HarnessList harnesses={link.harnesses} agents={agents} />
      ) : link.enrolled_at ? (
        <p className="text-small text-muted-foreground">The bridge has not reported Claude Code or Codex on this computer.</p>
      ) : null}
      {state !== "revoked" ? <RevokeBridge link={link} onRevoked={onRevoked} /> : null}
    </section>
  );
}

function RevokeBridge({ link, onRevoked }: { link: BridgeLink; onRevoked?: () => void }) {
  const [open, setOpen] = useState(false);
  const { toast } = useToast();
  const refresh = useRefreshBridge();
  return (
    <div className="flex flex-wrap items-center gap-3 border-t border-rule pt-4">
      <Button variant="danger-ghost" onClick={() => setOpen(true)}>
        Revoke bridge
      </Button>
      <p className="basis-full text-caption text-muted-foreground">
        Revoking ends this computer&apos;s credential and any unused code at once. The bridge disconnects; its agents stay on the map without a connection.
      </p>
      <ConfirmDialog
        open={open}
        onOpenChange={setOpen}
        title={`Revoke ${link.label}?`}
        description="The bridge on this computer stops working at once and cannot be restored. To connect it again, enroll it with a new code."
        confirmLabel="Revoke bridge"
        destructive
        onConfirm={async () => {
          await bridgeApi.revokeLink(link.id);
          await refresh();
          toast({ title: "Bridge revoked", tone: "success" });
          onRevoked?.();
        }}
      />
    </div>
  );
}

/** On a bridge agent's detail page: where it runs and whether the bridge is up. */
export function BridgeAgentNote({ linkId }: { linkId: string | null }) {
  const { link } = useBridgeLink(linkId);
  if (!linkId) return null;
  return (
    <Notice
      title={link ? `On this computer, through the bridge on ${link.label}` : "On this computer, through the bridge"}
      action={
        <Button variant="secondary" size="sm" render={<Link href="/settings" />} nativeButton={false}>
          Manage bridge
        </Button>
      }
    >
      {link ? (
        <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <BridgeStatePill link={link} variant="plain" />
          <BridgeLastSeen link={link} />
          <span>It takes handoffs only while the bridge runs there.</span>
        </span>
      ) : (
        "It takes handoffs only while the bridge runs there."
      )}
    </Notice>
  );
}
