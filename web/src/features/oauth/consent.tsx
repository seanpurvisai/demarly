"use client";

import { useState, type ReactNode } from "react";

import { BrandMark } from "@/components/shell/brand";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { IdTag } from "@/components/ui/id-tag";
import { Notice } from "@/components/ui/notice";
import { Panel, PanelBody, PanelHeader, PanelTitle } from "@/components/ui/card";
import { SectionSlug } from "@/components/ui/section-slug";
import { SkeletonRows } from "@/components/ui/skeleton";
import { Working } from "@/components/ui/working";
import { isApiError } from "@/lib/api";
import { PRODUCT_NAME } from "@/lib/brand";
import { useApi } from "@/lib/swr";

import { oauthApi } from "./api";
import { authorizeErrorMessage, explainScopes, kindLabel, requestErrorMessage, safeRedirect } from "./copy";
import type { OAuthRequestView } from "./types";

/** The consent screen for `/oauth/authorize?request=oar_...` (or `?error=...`). Outside the app shell. */
export function ConsentScreen({ requestId, error }: { requestId: string | null; error: string | null }) {
  return (
    <main className="mx-auto flex min-h-dvh w-full max-w-[640px] flex-col gap-6 px-4 py-10 sm:px-6">
      <div className="flex items-center gap-3">
        <BrandMark size={28} title={PRODUCT_NAME} />
        <span className="font-display text-section">{PRODUCT_NAME}</span>
      </div>
      {requestId ? (
        <ConsentRequest requestId={requestId} />
      ) : (
        <Problem {...authorizeErrorMessage(error ?? "invalid_request")} />
      )}
    </main>
  );
}

function Problem({ title, detail }: { title: string; detail: string }) {
  return (
    <div className="flex flex-col gap-3">
      <SectionSlug>Connect an outside account</SectionSlug>
      <h1 className="font-display text-title">Nothing to approve</h1>
      <Notice tone="attention" title={title} live>
        {detail}
      </Notice>
      <p className="text-small text-muted-foreground">You can close this tab.</p>
    </div>
  );
}

function ConsentRequest({ requestId }: { requestId: string }) {
  const { data, error, isLoading } = useApi<OAuthRequestView>(oauthApi.requestPath(requestId), {
    revalidateOnFocus: false,
    shouldRetryOnError: false,
  });
  if (isLoading) {
    return (
      <div className="flex flex-col gap-4">
        <Working label="Loading the request" />
        <SkeletonRows rows={4} />
      </div>
    );
  }
  if (error || !data) {
    const status = isApiError(error) ? error.status : 0;
    const code = isApiError(error) ? error.code : "network_error";
    return <Problem {...requestErrorMessage(status, code, error?.message ?? "The request could not be loaded.")} />;
  }
  return <ConsentForm key={data.id} view={data} />;
}

function ConsentForm({ view }: { view: OAuthRequestView }) {
  const explained = explainScopes(view.scopes);
  const [chosen, setChosen] = useState<Set<string>>(() => new Set(view.requested_scopes ?? view.scopes));
  const [pending, setPending] = useState<"allow" | "deny" | null>(null);
  const [leaving, setLeaving] = useState<boolean>(false);
  const [failure, setFailure] = useState<{ title: string; detail: string } | null>(null);
  const clientName = view.client.name;
  const nothingChosen = view.scopes.length > 0 && chosen.size === 0;

  async function answer(approve: boolean) {
    setPending(approve ? "allow" : "deny");
    setFailure(null);
    try {
      const result = await oauthApi.decide(view.id, approve ? { approve, scopes: Array.from(chosen) } : { approve });
      const target = safeRedirect(result.redirect_url);
      if (!target) {
        setFailure({ title: "Demarly will not open the app's return address", detail: "It is not a safe address. You can close this tab." });
        return;
      }
      setLeaving(true);
      window.location.assign(target);
    } catch (err) {
      const status = isApiError(err) ? err.status : 0;
      const code = isApiError(err) ? err.code : "network_error";
      setFailure(requestErrorMessage(status, code, err instanceof Error ? err.message : "Try again."));
    } finally {
      setPending(null);
    }
  }

  if (leaving) {
    return (
      <div className="flex flex-col gap-3">
        <h1 className="font-display text-title">Answer sent</h1>
        <Working label={`Returning to ${view.redirect_host}`} />
        <p className="text-small text-muted-foreground">If nothing happens, you can close this tab and go back to the app.</p>
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col gap-2">
        <SectionSlug>Connect an outside account</SectionSlug>
        <h1 className="font-display text-title">Allow {clientName} to use {PRODUCT_NAME}?</h1>
        <p className="text-body text-muted-foreground">
          {clientName} wants to reach your workspace through the link{" "}
          <span className="font-semibold text-foreground">{view.link.label}</span>. It can do only what you allow below.
        </p>
      </div>

      <Notice tone="attention" title="This grants the outside account access through this link">
        Access is per account, not per chat. Every chat and agent on the account you are connecting through{" "}
        {clientName} can use it. You can revoke it at any time under Settings, Links.
      </Notice>

      <Panel>
        <PanelHeader>
          <PanelTitle>{view.link.label}</PanelTitle>
          <Badge variant="strong">{kindLabel(view.link.kind)}</Badge>
        </PanelHeader>
        <PanelBody className="flex flex-col gap-3 text-small">
          <Row label="Link">
            <IdTag id={view.link.id} />
          </Row>
          <Row label="Agents behind it">
            {view.link.agents.length === 0 ? (
              <span className="text-muted-foreground">No agents are attached to this link yet.</span>
            ) : (
              <ul className="flex flex-col gap-1">
                {view.link.agents.map((agent, i) => (
                  <li key={agent.public_id ?? i}>
                    <span className="font-semibold">{agent.name ?? "Unnamed agent"}</span>
                    {agent.title ? <span className="text-muted-foreground"> · {agent.title}</span> : null}
                  </li>
                ))}
              </ul>
            )}
          </Row>
          <Row label="Requested by">
            <span>
              {clientName}
              {view.client.host ? <span className="text-muted-foreground"> ({view.client.host})</span> : null}
            </span>
          </Row>
          <Row label="Returns to">
            <span className="font-mono">{view.redirect_host}</span>
          </Row>
        </PanelBody>
      </Panel>

      <fieldset className="flex flex-col gap-1">
        <legend className="mb-2 font-display text-section">What it can do</legend>
        {explained.length === 0 ? (
          <p className="text-small text-muted-foreground">
            Nothing beyond confirming the connection: this link holds no permissions yet.
          </p>
        ) : (
          explained.map((item) => (
            <label
              key={item.scope}
              className="flex min-h-11 cursor-pointer items-start gap-3 border-b border-rule py-3 last:border-b-0"
            >
              <Checkbox
                className="mt-1"
                checked={chosen.has(item.scope)}
                onCheckedChange={(checked) =>
                  setChosen((prev) => {
                    const next = new Set(prev);
                    if (checked) next.add(item.scope);
                    else next.delete(item.scope);
                    return next;
                  })
                }
              />
              <span className="flex min-w-0 flex-col gap-0.5">
                <span className="text-small font-semibold">{item.title}</span>
                <span className="text-small text-muted-foreground">{item.detail}</span>
                <span className="font-mono text-caption text-muted-foreground">{item.scope}</span>
              </span>
            </label>
          ))
        )}
      </fieldset>

      {failure ? (
        <Notice tone="danger" title={failure.title} live>
          {failure.detail}
        </Notice>
      ) : null}

      <div className="flex flex-wrap items-center justify-end gap-2 border-t border-rule pt-4">
        <Button variant="secondary" onClick={() => answer(false)} pending={pending === "deny"} disabled={pending !== null}>
          Deny
        </Button>
        <Button
          variant="primary"
          onClick={() => answer(true)}
          pending={pending === "allow"}
          disabled={pending !== null || nothingChosen}
        >
          Allow
        </Button>
      </div>
      {nothingChosen ? <p className="text-right text-caption text-muted-foreground">Choose at least one permission, or deny.</p> : null}
    </div>
  );
}

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="grid grid-cols-[9rem_1fr] gap-3">
      <span className="text-muted-foreground">{label}</span>
      <div className="min-w-0">{children}</div>
    </div>
  );
}

