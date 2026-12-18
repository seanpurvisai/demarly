"use client";
// OAuth grants on one link: outside accounts that signed in through the consent page (docs/build/OAUTH.md §4).
import { ShieldCheck } from "lucide-react";
import { useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { SectionSlug } from "@/components/ui/section-slug";
import { Skeleton } from "@/components/ui/skeleton";
import { StatusPill } from "@/components/ui/status-pill";
import { useToast } from "@/components/ui/toast";
import { ErrorNotice } from "@/features/agents/error-notice";
import type { Link } from "@/features/agents/types";
import { oauthApi } from "@/features/oauth/api";
import type { OAuthGrant } from "@/features/oauth/types";
import { formatRelative } from "@/lib/format";
import { useApi } from "@/lib/swr";

const REASONS: Record<string, string> = {
  user: "Revoked by you",
  client: "Signed out by the app",
  code_reuse: "Revoked: a sign-in code was reused",
  refresh_reuse: "Revoked: a refresh token was reused",
};

export function grantsPath(linkId: string, includeRevoked: boolean) {
  return `/oauth/links/${encodeURIComponent(linkId)}/grants${includeRevoked ? "?include_revoked=true" : ""}`;
}

function GrantRow({ grant, onRevoke }: { grant: OAuthGrant; onRevoke: (g: OAuthGrant) => void }) {
  const revoked = grant.status === "revoked";
  return (
    <li className="flex flex-wrap items-start gap-x-3 gap-y-2 rounded-lg border border-rule bg-surface px-4 py-3">
      <span className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-md bg-surface-muted text-muted-foreground">
        <ShieldCheck className="size-4" aria-hidden="true" />
      </span>
      <span className="min-w-0 flex-1">
        <span className="flex flex-wrap items-center gap-2">
          <span className="truncate text-small font-semibold">{grant.client.name || grant.client.host || "An app"}</span>
          {grant.client.host ? <span className="truncate text-caption text-muted-foreground">{grant.client.host}</span> : null}
          <StatusPill status={revoked ? "cancelled" : "connected"} label={revoked ? "Revoked" : grant.status === "pending" ? "Pending" : "Active"} variant="plain" />
        </span>
        <span className="mt-1 flex flex-wrap gap-1">
          {grant.scopes.map((s) => (
            <Badge key={s}>{s}</Badge>
          ))}
        </span>
        <span className="tabular mt-1.5 block text-caption text-subtle-foreground">
          Granted {formatRelative(grant.created_at)} · {grant.last_used_at ? `last used ${formatRelative(grant.last_used_at)}` : "not used yet"}
          {revoked && grant.revoked_at ? ` · ${REASONS[grant.revoked_reason ?? ""] ?? "Revoked"} ${formatRelative(grant.revoked_at)}` : ""}
        </span>
      </span>
      {!revoked ? (
        <Button variant="danger-ghost" size="sm" onClick={() => onRevoke(grant)}>
          Revoke
        </Button>
      ) : null}
    </li>
  );
}

export function GrantSection({ link }: { link: Link }) {
  const { toast } = useToast();
  const [showRevoked, setShowRevoked] = useState(false);
  const { data, error, isLoading, mutate } = useApi<OAuthGrant[]>(grantsPath(link.id, showRevoked));
  const [target, setTarget] = useState<OAuthGrant | null>(null);

  // A build without the OAuth package answers 404; say so quietly rather than as an error.
  const missing = error?.status === 404 && !data;

  return (
    <section className="flex flex-col gap-4 border-t border-rule pt-6" aria-label="Signed-in apps">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <SectionSlug>Signed-in apps</SectionSlug>
        {!missing ? (
          <label className="flex items-center gap-2 text-small text-muted-foreground">
            <Checkbox checked={showRevoked} onCheckedChange={(v) => setShowRevoked(v === true)} /> Show revoked
          </label>
        ) : null}
      </div>
      <p className="-mt-2 text-small text-muted-foreground">
        Apps that connected to this link by signing in (OAuth) instead of with a token. Revoking one signs it out at once.
      </p>
      {missing ? (
        <p className="text-small text-muted-foreground">Sign-in for apps is not available on this API.</p>
      ) : error && !data ? (
        <ErrorNotice error={error} what="signed-in apps" onRetry={() => void mutate()} />
      ) : isLoading || !data ? (
        <Skeleton className="h-16 w-full" />
      ) : data.length === 0 ? (
        <p className="rounded-lg border border-dashed border-rule-strong px-4 py-5 text-center text-small text-muted-foreground">
          {showRevoked ? "No app has signed in through this link." : "No app is signed in through this link."}
        </p>
      ) : (
        <ul className="flex flex-col gap-2" aria-label="Signed-in apps">
          {data.map((g) => (
            <GrantRow key={g.id} grant={g} onRevoke={setTarget} />
          ))}
        </ul>
      )}

      <ConfirmDialog
        open={!!target}
        onOpenChange={(o) => !o && setTarget(null)}
        title={`Sign out ${target?.client.name || "this app"}?`}
        description="Its access through this link ends at once. It can sign in again only if you approve it again."
        confirmLabel="Revoke access"
        destructive
        onConfirm={async () => {
          if (!target) return;
          await oauthApi.revokeGrant(target.id);
          await mutate();
          toast({ title: "Access revoked", tone: "success" });
        }}
      />
    </section>
  );
}
