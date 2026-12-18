"use client";
// Edit one link: label, scopes, write policy, wake, enable or disable, tokens, revoke.
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { CodeBlock } from "@/components/ui/code-block";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { FormField } from "@/components/ui/form-field";
import { IdTag } from "@/components/ui/id-tag";
import { Input } from "@/components/ui/input";
import { Notice } from "@/components/ui/notice";
import { SectionSlug } from "@/components/ui/section-slug";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { StatusPill } from "@/components/ui/status-pill";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { useToast } from "@/components/ui/toast";
import { formatRelative } from "@/lib/format";

import { agentsApi } from "@/features/agents/api";
import { ALL_SCOPES, SCOPE_COPY, WRITE_POLICY_COPY, WRITE_POLICY_NOTE, kindInfo, linkStatusPill, tokenStatus, wakeEdit } from "@/features/agents/contract";
import { ErrorNotice, actionMessage } from "@/features/agents/error-notice";
import { useLink, useLinkTokens, useRefreshAgents } from "@/features/agents/hooks";
import type { Link, Scope, WritePolicy } from "@/features/agents/types";

import { BridgeLinkSection } from "@/features/bridge/bridge-link-section";

import { GrantSection } from "./grant-section";

const EXPIRY = [
  { value: "90", label: "90 days", days: 90 as number | null },
  { value: "30", label: "30 days", days: 30 as number | null },
  { value: "365", label: "1 year", days: 365 as number | null },
  { value: "none", label: "Never expires", days: null as number | null },
];

export function LinkPanel({ linkId, onGone }: { linkId: string; onGone: () => void }) {
  const { data: link, error, isLoading, mutate } = useLink(linkId);
  if (error && !link) {
    if (error.status === 404) return <Notice title="This link is gone">It may have been revoked from another window.</Notice>;
    return <ErrorNotice error={error} what="this link" onRetry={() => void mutate()} />;
  }
  if (isLoading || !link) {
    return (
      <div className="flex flex-col gap-4" aria-busy="true">
        <Skeleton className="h-6 w-1/2" />
        <Skeleton className="h-9 w-full" />
        <Skeleton className="h-32 w-full" />
      </div>
    );
  }
  return <LinkForm key={link.id} link={link} onGone={onGone} />;
}

function LinkForm({ link, onGone }: { link: Link; onGone: () => void }) {
  const { toast } = useToast();
  const refresh = useRefreshAgents();
  const [label, setLabel] = useState(link.label);
  const [scopes, setScopes] = useState<Scope[]>(link.scopes);
  const [policy, setPolicy] = useState<WritePolicy>(link.write_policy);
  const [wakeUrl, setWakeUrl] = useState(link.wake?.url ?? "");
  const [wakeKey, setWakeKey] = useState("");
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirmRevoke, setConfirmRevoke] = useState(false);
  const revoked = link.status === "revoked";
  const pill = linkStatusPill(link.status);
  // A bridge link has no tokens, wake or MCP address to set up: the bridge program holds its own
  // credential and gets a short-lived MCP token per run. Its state and revoke live in BridgeLinkSection.
  const isBridge = link.kind === "bridge";

  const save = async () => {
    setSaveError(null);
    const wake = wakeEdit(link.wake, wakeUrl, wakeKey);
    if (!wake.ok) {
      setSaveError(wake.error);
      return;
    }
    setSaving(true);
    try {
      await agentsApi.updateLink(link.id, { label: label.trim(), scopes, write_policy: policy, ...wake.patch });
      setWakeKey("");
      await refresh();
      toast({ title: "Link saved", tone: "success" });
    } catch (err) {
      setSaveError(actionMessage(err));
    } finally {
      setSaving(false);
    }
  };

  const setStatus = async (status: "active" | "disabled") => {
    setBusy(true);
    try {
      await agentsApi.updateLink(link.id, { status });
      await refresh();
      toast({ title: status === "disabled" ? "Link disabled" : "Link enabled", description: status === "disabled" ? "Its agents cannot use it until you enable it." : undefined, tone: "success" });
    } catch (err) {
      toast({ title: "Could not change the link", description: actionMessage(err), tone: "danger" });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex flex-col gap-8">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <StatusPill status={pill.status} label={pill.label} />
        <IdTag id={link.public_id} copyable />
        <span className="text-small text-muted-foreground">{kindInfo(link.kind).name}</span>
        <span className="text-small text-muted-foreground tabular">{link.last_seen_at ? `Last seen ${formatRelative(link.last_seen_at)}` : "Never used"}</span>
      </div>

      {revoked ? <Notice tone="attention" title="This link is revoked">Its tokens no longer work. It stays here as a record.</Notice> : null}

      {isBridge ? (
        <BridgeLinkSection
          linkId={link.id}
          onRevoked={() => {
            void refresh();
            onGone();
          }}
        />
      ) : (
        <CodeBlock label="MCP address" code={link.mcp_url} />
      )}

      <section className="flex flex-col gap-4" aria-label="Settings">
        <SectionSlug>Access</SectionSlug>
        <p className="text-small text-muted-foreground">
          Access belongs to the whole link. {link.agent_count === 1 ? "The one agent behind it shares" : `The ${link.agent_count} agents behind it share`} what you allow here.
        </p>
        <FormField label="Label" required error={label.trim() ? undefined : "Give the link a label."}>
          <Input value={label} onChange={(e) => setLabel(e.target.value)} maxLength={80} disabled={revoked} />
        </FormField>
        <fieldset className="flex flex-col gap-1" disabled={revoked}>
          <legend className="mb-1 text-small font-semibold">What it may do</legend>
          {ALL_SCOPES.map((s) => (
            <label key={s} className="flex min-h-11 items-start gap-3 border-b border-rule py-2 md:min-h-10">
              <Checkbox checked={scopes.includes(s)} onCheckedChange={() => setScopes((cur) => (cur.includes(s) ? cur.filter((x) => x !== s) : [...cur, s]))} className="mt-1" />
              <span className="min-w-0">
                <span className="block text-small font-semibold">{SCOPE_COPY[s].label} <span className="font-mono text-caption font-normal text-muted-foreground">{s}</span></span>
                <span className="block text-caption text-muted-foreground">{SCOPE_COPY[s].explain}</span>
              </span>
            </label>
          ))}
        </fieldset>
        <div className="flex flex-col gap-2">
          <span className="text-small font-semibold">Writes to your apps</span>
          {policy === "allow" ? (
            <div className="flex flex-wrap items-center gap-3">
              <span className="text-small text-muted-foreground">
                {WRITE_POLICY_COPY.allow.explain}
              </span>
              <Button variant="secondary" size="sm" onClick={() => setPolicy("require_approval")} disabled={revoked}>
                Require approval
              </Button>
            </div>
          ) : (
            <span className="text-small text-muted-foreground">
              {WRITE_POLICY_NOTE}
              {link.write_policy === "allow" ? " Save to apply." : null}
            </span>
          )}
        </div>
        {!isBridge ? (
          <>
        <FormField label="Wake URL" hint="Optional. A webhook Demarly calls, with ids only, when a handoff arrives. Clear it to remove the wake." optional>
          <Input type="url" value={wakeUrl} onChange={(e) => setWakeUrl(e.target.value)} placeholder="https://" disabled={revoked} autoComplete="off" />
        </FormField>
        <FormField
          label="Wake key"
          hint={link.wake?.has_key ? "A key is stored. Type a new one only to replace it." : "Stored encrypted and never shown again."}
          optional
        >
          <Input type="password" value={wakeKey} onChange={(e) => setWakeKey(e.target.value)} autoComplete="new-password" disabled={revoked} />
        </FormField>
          </>
        ) : null}
        {saveError ? <Notice tone="danger" live title="Could not save">{saveError}</Notice> : null}
        <div>
          <Button variant="primary" onClick={save} pending={saving} disabled={revoked || !label.trim() || scopes.length === 0}>
            Save changes
          </Button>
        </div>
      </section>

      {!revoked && !isBridge ? <TokenSection link={link} /> : null}
      <GrantSection link={link} />

      {!revoked ? (
        <section className="flex flex-wrap items-center gap-3 border-t border-rule pt-6" aria-label="Disable or revoke">
          <Button onClick={() => setStatus(link.status === "disabled" ? "active" : "disabled")} pending={busy}>
            {link.status === "disabled" ? "Enable link" : "Disable link"}
          </Button>
          {!isBridge ? (
            <Button variant="danger-ghost" onClick={() => setConfirmRevoke(true)}>
              Revoke link
            </Button>
          ) : null}
          <p className="basis-full text-caption text-muted-foreground">
            {isBridge
              ? "Disabling is reversible: the bridge cannot connect until you enable the link again. Revoke it in the bridge section above."
              : "Disabling is reversible. Revoking ends the link and all its tokens for good; the agents behind it stay on the map without a link."}
          </p>
        </section>
      ) : null}

      <ConfirmDialog
        open={confirmRevoke}
        onOpenChange={setConfirmRevoke}
        title={`Revoke ${link.label}?`}
        description={`Every token on this link stops working at once and cannot be restored. ${link.agent_count ? `The ${link.agent_count === 1 ? "agent" : `${link.agent_count} agents`} behind it will lose its connection.` : ""}`}
        confirmLabel="Revoke link"
        destructive
        onConfirm={async () => {
          await agentsApi.deleteLink(link.id);
          await refresh();
          toast({ title: "Link revoked", tone: "success" });
          onGone();
        }}
      />
    </div>
  );
}

function TokenSection({ link }: { link: Link }) {
  const { toast } = useToast();
  const refresh = useRefreshAgents();
  const { data: tokens, error, isLoading, mutate } = useLinkTokens(link.id);
  const [name, setName] = useState("");
  const [expiry, setExpiry] = useState("90");
  const [busy, setBusy] = useState(false);
  const [mintError, setMintError] = useState<string | null>(null);
  const [secret, setSecret] = useState<{ name: string; value: string } | null>(null);
  const [revoking, setRevoking] = useState<string | null>(null);
  const items = Object.fromEntries(EXPIRY.map((e) => [e.value, e.label]));

  const mint = async () => {
    setBusy(true);
    setMintError(null);
    try {
      const days = EXPIRY.find((e) => e.value === expiry)?.days ?? 90;
      const res = await agentsApi.mintToken(link.id, { name: name.trim(), ttl_days: days });
      setSecret({ name: res.token.name, value: res.secret });
      setName("");
      await Promise.all([mutate(), refresh()]);
    } catch (err) {
      setMintError(actionMessage(err));
    } finally {
      setBusy(false);
    }
  };

  const target = tokens?.find((t) => t.id === revoking);

  return (
    <section className="flex flex-col gap-4 border-t border-rule pt-6" aria-label="Tokens">
      <SectionSlug>Tokens</SectionSlug>
      {secret ? (
        <div className="flex flex-col gap-3">
          <CodeBlock label={`Token “${secret.name}” (shown once)`} code={secret.value} wrap />
          <Notice tone="attention" live title="You will not see this again" action={<Button variant="secondary" size="sm" onClick={() => setSecret(null)}>I have copied it</Button>}>
            Copy it now. If you lose it, make another and revoke this one.
          </Notice>
        </div>
      ) : null}

      {error && !tokens ? (
        <ErrorNotice error={error} what="tokens" onRetry={() => void mutate()} />
      ) : isLoading || !tokens ? (
        <Skeleton className="h-20 w-full" />
      ) : tokens.length === 0 ? (
        <p className="text-small text-muted-foreground">No tokens yet. Make one below to let an agent call this link.</p>
      ) : (
        <Table aria-label="Tokens">
          <TableHeader>
            <TableRow>
              <TableHead>Name</TableHead>
              <TableHead>State</TableHead>
              <TableHead className="hidden sm:table-cell">Expires</TableHead>
              <TableHead className="hidden sm:table-cell">Last used</TableHead>
              <TableHead>
                <span className="sr-only">Actions</span>
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {tokens.map((t) => {
              const st = tokenStatus(t);
              return (
                <TableRow key={t.id}>
                  <TableCell className="max-w-40 truncate font-semibold">{t.name}</TableCell>
                  <TableCell>
                    <StatusPill status={st.status} label={st.label} variant="plain" />
                  </TableCell>
                  <TableCell className="hidden text-muted-foreground sm:table-cell">{t.expires_at ? formatRelative(t.expires_at) : "Never"}</TableCell>
                  <TableCell className="hidden text-muted-foreground sm:table-cell">{t.last_used_at ? formatRelative(t.last_used_at) : "Never"}</TableCell>
                  <TableCell className="text-right">
                    {!t.revoked_at ? (
                      <Button variant="danger-ghost" size="sm" onClick={() => setRevoking(t.id)}>
                        Revoke
                      </Button>
                    ) : null}
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      )}

      <div className="flex flex-wrap items-end gap-3">
        <FormField label="New token name" className="min-w-48 flex-1">
          <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="For example, laptop" maxLength={80} />
        </FormField>
        <FormField label="Expires">
          {(f) => (
            <Select items={items} value={expiry} onValueChange={(v) => v && setExpiry(String(v))}>
              <SelectTrigger {...f} className="w-44">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {EXPIRY.map((e) => (
                  <SelectItem key={e.value} value={e.value}>
                    {e.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          )}
        </FormField>
        <Button variant="secondary" onClick={mint} pending={busy} disabled={!name.trim()}>
          Make a token
        </Button>
      </div>
      {mintError ? <Notice tone="danger" live title="Could not make a token">{mintError}</Notice> : null}

      <ConfirmDialog
        open={!!target}
        onOpenChange={(o) => !o && setRevoking(null)}
        title={`Revoke “${target?.name ?? "token"}”?`}
        description="Anything using this token loses access at once. This cannot be undone."
        confirmLabel="Revoke token"
        destructive
        onConfirm={async () => {
          if (!target) return;
          await agentsApi.revokeToken(link.id, target.id);
          await Promise.all([mutate(), refresh()]);
          toast({ title: "Token revoked", tone: "success" });
        }}
      />
    </section>
  );
}
