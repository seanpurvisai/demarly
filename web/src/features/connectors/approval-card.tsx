"use client";
import Link from "next/link";
import { useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { IdTag } from "@/components/ui/id-tag";
import { Notice } from "@/components/ui/notice";
import { Panel } from "@/components/ui/card";
import { StatusPill } from "@/components/ui/status-pill";
import { formatDateTime, formatRelative } from "@/lib/format";
import { isApiError } from "@/lib/api";

import { connectorsApi } from "./api";
import { errorMessage } from "./common";
import { useConnectorsDemo } from "./demo-context";
import { refreshApprovals, refreshConnectors } from "./hooks";
import { approvalHeadline, displayApp, approvalStatusView, previewEntries, previewPayload, requestedToolkit } from "./logic";
import { KeyValueList } from "./payload-preview";
import type { Approval } from "./types";

type Decision = "approve" | "reject";

/**
 * One approval: summary, who asked, the payload as key/value rows, and Approve / Reject while it waits.
 * It decides for itself (POST approve or reject), shows the outcome, and refreshes the approval lists.
 *
 *   <ApprovalCard approval={a} />
 *
 * - `primary`: make Approve the solid lime button. Use it on one card per view.
 * - `onConnect`: for connector requests; defaults to a link to the Connectors page, Browse apps tab.
 * - `onChange`: called with the updated approval after a decision.
 */
export function ApprovalCard({
  approval,
  primary = false,
  onConnect,
  onChange,
}: {
  approval: Approval;
  primary?: boolean;
  onConnect?: (toolkit: string | null) => void;
  onChange?: (approval: Approval) => void;
}) {
  const [decided, setDecided] = useState<Approval | null>(null);
  const [busy, setBusy] = useState<Decision | null>(null);
  const [error, setError] = useState<string | null>(null);
  const inFlight = useRef(false);
  const demo = useConnectorsDemo();
  const connect = onConnect ?? demo?.blocked;

  // The server copy wins once it has left "pending"; until then show what this card just decided.
  const shown = approval.status !== "pending" ? approval : decided && decided.id === approval.id ? decided : approval;
  const pending = shown.status === "pending";
  const request = shown.kind === "connector_request";
  const view = approvalStatusView(shown);
  const toolkit = requestedToolkit(shown);

  const decide = async (d: Decision) => {
    if (demo) return demo.blocked();
    if (inFlight.current) return; // never double-submit
    inFlight.current = true;
    setBusy(d);
    setError(null);
    try {
      const next = d === "approve" ? await connectorsApi.approve(approval.id) : await connectorsApi.reject(approval.id);
      setDecided(next);
      onChange?.(next);
    } catch (err) {
      if (isApiError(err) && err.status === 409) {
        setError("This was already decided somewhere else. The list is refreshing.");
      } else {
        setError(errorMessage(err, "The server did not confirm your decision."));
      }
    } finally {
      await Promise.all([refreshApprovals(), refreshConnectors()]);
      inFlight.current = false;
      setBusy(null);
    }
  };

  const preview = request ? null : previewPayload(shown.payload);
  const requestDetails = request ? previewEntries(shown.payload, ["toolkit", "toolkit_name", "app"]) : [];
  const resultEntries = shown.status === "executed" ? previewEntries(shown.result).slice(0, 8) : [];
  const connectHref = `/connectors?tab=browse${toolkit ? `&q=${encodeURIComponent(toolkit)}` : ""}`;

  return (
    <Panel aria-busy={busy !== null || undefined} aria-label={approvalHeadline(shown)} className="flex flex-col overflow-hidden rounded-[12px]">
      <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2 border-b border-rule px-4 py-3">
        <div className="min-w-0 flex-[1_1_14rem] [overflow-wrap:anywhere]">
          <h3 className="text-small font-semibold" title={approvalHeadline(shown)}>
            {approvalHeadline(shown)}
          </h3>
          <p className="mt-0.5 flex flex-wrap items-center gap-x-2 text-caption text-muted-foreground">
            <span>{shown.link_label ? `Asked by ${shown.link_label}` : "Asked by an agent"}</span>
            <span aria-hidden="true">·</span>
            <span className="tabular" title={formatDateTime(shown.created_at)}>
              {formatRelative(shown.created_at)}
            </span>
            <IdTag id={shown.public_id} tone="muted" />
          </p>
        </div>
        <StatusPill status={view.status} label={view.label || undefined} />
      </div>

      <div className="flex flex-col gap-3 px-4 py-3">
        {preview ? (
          <>
            {preview.toolkit || preview.tool ? (
              <p className="text-small [overflow-wrap:anywhere]">
                {preview.toolkit ? <span className="font-semibold">{preview.toolkit}</span> : null}
                {preview.toolkit && preview.tool ? <span className="text-muted-foreground"> · </span> : null}
                {preview.tool ? <code className="font-mono text-caption">{preview.tool}</code> : null}
              </p>
            ) : null}
            <KeyValueList entries={preview.args} />
          </>
        ) : null}

        {request ? (
          <>
            <p className="text-small text-muted-foreground">
              {toolkit ? "Connect it once and every agent you allow can use it." : "Connect it from Browse apps, and every agent you allow can use it."}
            </p>
            {requestDetails.length > 0 ? <KeyValueList entries={requestDetails} /> : null}
          </>
        ) : null}

        {shown.status === "executed" ? (
          <section aria-label="Result">
            <p className="mb-1 text-caption font-semibold text-muted-foreground">Result</p>
            {resultEntries.length > 0 ? <KeyValueList entries={resultEntries} /> : <p className="text-small">It ran. The app returned nothing to show.</p>}
          </section>
        ) : null}

        {shown.status === "approved" && !request ? (
          <Notice tone="attention" title="Waiting for the app to confirm the result">
            The change may already have happened. Check the connected app before requesting it again.
          </Notice>
        ) : null}
        {shown.status === "failed" ? (
          <Notice tone="danger" title="No successful result recorded">
            {shown.error ?? "The app returned an error."}
            {!request ? " Check the connected app before requesting this change again." : null}
          </Notice>
        ) : null}
        {shown.status === "rejected" && !request ? <p className="text-small text-muted-foreground">Rejected. Nothing was sent.</p> : null}
        {shown.status === "expired" ? <p className="text-small text-muted-foreground">This expired before anyone decided. Nothing was sent.</p> : null}
        {shown.decided_at && !pending ? (
          <p className="tabular text-caption text-muted-foreground" title={formatDateTime(shown.decided_at)}>
            Decided {formatRelative(shown.decided_at)}
          </p>
        ) : null}

        {error && pending ? (
          <Notice tone="danger" title="Could not confirm your decision." live>
            {error}
            {!request ? " Check the connected app and approval status before trying again." : null}
          </Notice>
        ) : null}
      </div>

      {pending ? (
        <div className="flex flex-wrap items-center justify-end gap-2 border-t border-rule px-4 py-3">
          {request ? (
            <>
              <Button variant="secondary" pending={busy === "reject"} disabled={busy !== null} onClick={() => void decide("reject")}>
                Dismiss
              </Button>
              {connect ? (
                <Button variant={primary ? "primary" : "secondary"} disabled={busy !== null} onClick={() => connect(toolkit)}>
                  Connect {toolkit ? displayApp(toolkit) : "an app"}
                </Button>
              ) : (
                <Button variant={primary ? "primary" : "secondary"} disabled={busy !== null} render={<Link href={connectHref} />} nativeButton={false}>
                  Connect {toolkit ? displayApp(toolkit) : "an app"}
                </Button>
              )}
            </>
          ) : (
            <>
              <Button variant="secondary" pending={busy === "reject"} disabled={busy !== null} onClick={() => void decide("reject")}>
                Reject
              </Button>
              <Button variant={primary ? "primary" : "secondary"} pending={busy === "approve"} disabled={busy !== null} onClick={() => void decide("approve")}>
                Approve
              </Button>
            </>
          )}
        </div>
      ) : null}
    </Panel>
  );
}
