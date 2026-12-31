"use client";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { SkeletonRows } from "@/components/ui/skeleton";

import { ApprovalCard } from "./approval-card";
import { LoadError } from "./common";
import { useApprovals } from "./hooks";

type Filter = "pending" | "all";

export function ApprovalsTab({ onConnect }: { onConnect: (toolkit: string | null) => void }) {
  const [filter, setFilter] = useState<Filter>("pending");
  const waiting = useApprovals("pending");
  const approved = useApprovals("approved");
  const all = useApprovals(undefined);
  const active = filter === "pending" ? waiting : all;
  // Separate reads can straddle a decision. An approved write must never show decision buttons again.
  const settled = new Set(all.data?.filter((a) => a.status !== "pending" && a.status !== "approved").map((a) => a.id));
  const claimed = new Map(approved.data?.filter((a) => a.kind === "connector_write" && !settled.has(a.id)).map((a) => [a.id, a]));
  for (const a of all.data ?? []) {
    if (a.status === "approved" && a.kind === "connector_write") claimed.set(a.id, a);
  }
  const outstanding = Array.from(claimed.values());
  const decisions = waiting.data?.filter((a) => !claimed.has(a.id) && !settled.has(a.id));
  const items = filter === "pending" ? decisions ?? [] : (all.data ?? []).map((a) => claimed.get(a.id) ?? a);
  const waitingCount = decisions && approved.data ? decisions.length + outstanding.length : undefined;
  const firstPending = items.find((a) => a.status === "pending")?.id;

  return (
    <div className="flex flex-col gap-4">
      <div role="group" aria-label="Filter approvals" className="flex w-fit items-center gap-1 rounded-[9px] bg-surface-muted p-1">
        <Button size="sm" variant={filter === "pending" ? "secondary" : "ghost"} aria-pressed={filter === "pending"} onClick={() => setFilter("pending")}>
          Waiting{waitingCount !== undefined ? ` (${waitingCount})` : ""}
        </Button>
        <Button size="sm" variant={filter === "all" ? "secondary" : "ghost"} aria-pressed={filter === "all"} onClick={() => setFilter("all")}>
          All
        </Button>
      </div>

      {active.error ? <LoadError error={active.error} what="Approvals" onRetry={() => void active.mutate()} /> : null}
      {active.isLoading && !active.data ? <SkeletonRows rows={3} /> : null}

      {active.data && items.length === 0 && (filter === "all" || (approved.data && outstanding.length === 0)) ? (
        filter === "pending" ? (
          <EmptyState
            size="inline"
            title="Nothing is waiting for you"
            description="When an agent wants to change something in a connected app, the request lands here before anything is sent."
          />
        ) : (
          <EmptyState
            size="inline"
            title="No approvals yet"
            description="Writes that need your approval, and requests for apps you have not connected, will be listed here."
          />
        )
      ) : null}

      <ul className="flex max-w-[52rem] flex-col gap-3">
        {items.map((a) => (
          <li key={a.id}>
            <ApprovalCard approval={a} primary={a.id === firstPending} onConnect={onConnect} />
          </li>
        ))}
      </ul>
      {filter === "pending" && approved.error ? (
        <LoadError error={approved.error} what="Unconfirmed writes" onRetry={() => void approved.mutate()} />
      ) : null}
      {filter === "pending" && outstanding.length > 0 ? (
        <section className="flex max-w-[52rem] flex-col gap-3" aria-label="Unconfirmed writes">
          <h3 className="text-small font-semibold">Approved, awaiting a result</h3>
          {outstanding.map((a) => <ApprovalCard key={a.id} approval={a} />)}
        </section>
      ) : null}
    </div>
  );
}
