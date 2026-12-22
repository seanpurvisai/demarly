"use client";
// Proposals from agents: a list to triage and a review pane (current versus proposed) with Accept and Reject.
import Link, { useRouter, usePathname, useSearchParams } from "@/lib/workspace";
import { useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { List, ListRow } from "@/components/ui/list";
import { Notice } from "@/components/ui/notice";
import { Page } from "@/components/ui/page";
import { PageHeader } from "@/components/ui/page-header";
import { SkeletonRows } from "@/components/ui/skeleton";
import { Tabs, TabsList, TabsTab } from "@/components/ui/tabs";
import { useToast } from "@/components/ui/toast";
import { isApiError } from "@/lib/api";
import { formatCount, formatRelative } from "@/lib/format";

import { pageHref } from "./api";
import { useKnowledgeApi } from "./client";
import { DiffView } from "./diff-view";
import { ErrorNotice } from "./error-notice";
import { usePage, useProposals, useRefreshKnowledge } from "./hooks";
import type { Proposal } from "./types";

const STATUS_WORD: Record<Proposal["status"], string> = { pending: "Waiting", accepted: "Accepted", rejected: "Rejected", stale: "Out of date" };

export function Proposals() {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const [filter, setFilter] = useState<"pending" | "history">("pending");
  const pending = useProposals("pending");
  const all = useProposals();
  const list = filter === "pending" ? pending : all;
  const rows = (filter === "pending" ? (pending.data ?? []) : (all.data ?? []).filter((p) => p.status !== "pending")).slice();
  const selectedId = params.get("id");
  const selected = rows.find((p) => p.id === selectedId) ?? rows[0] ?? null;

  const select = (id: string | null) => router.replace(id ? `${pathname}?id=${encodeURIComponent(id)}` : pathname, { scroll: false });

  return (
    <Page width="default">
      <PageHeader
        slug="Review"
        title="Proposals"
        description="Edits your agents suggest. Nothing changes in a page until you accept it."
        ruled={false}
      >
        <Tabs value={filter} onValueChange={(v) => setFilter(v as "pending" | "history")}>
          <TabsList aria-label="Proposal filter" className="overflow-y-hidden">
            <TabsTab value="pending">
              Waiting
              {pending.data ? <Badge variant={pending.data.length ? "attention" : "neutral"}>{pending.data.length}</Badge> : null}
            </TabsTab>
            <TabsTab value="history">Decided</TabsTab>
          </TabsList>
        </Tabs>
      </PageHeader>

      {list.error && !list.data ? (
        <ErrorNotice error={list.error} onRetry={() => void list.mutate()} />
      ) : !list.data ? (
        <SkeletonRows rows={4} />
      ) : rows.length === 0 ? (
        <EmptyState
          size="inline"
          className="px-0"
          title={filter === "pending" ? "Nothing waiting for review" : "No decisions yet"}
          description={
            filter === "pending"
              ? "When an agent suggests an edit or a new page, it shows up here with the change laid out line by line."
              : "Accepted and rejected proposals stay here for reference."
          }
        />
      ) : (
        <div className="grid gap-6 min-[1300px]:grid-cols-[18rem_minmax(0,1fr)]">
          <List aria-label="Proposals" className="self-start rounded-sm border border-rule">
            {rows.map((p) => (
              <ListRow key={p.id} selected={selected?.id === p.id} className="items-start py-3" render={<button type="button" onClick={() => select(p.id)} />}>
                <span className="flex min-w-0 flex-1 flex-col gap-0.5">
                  <span className="truncate">{p.kind === "create" ? p.title : p.page_title}</span>
                  <span className="truncate text-caption font-normal text-muted-foreground">
                    {p.proposed_by.label} · {p.kind === "create" ? "new page" : "edit"} · {formatRelative(p.created_at)}
                  </span>
                  {p.summary ? <span className="line-clamp-2 text-caption font-normal">{p.summary}</span> : null}
                  {p.status !== "pending" ? <span className="text-caption font-normal text-muted-foreground">{STATUS_WORD[p.status]}</span> : null}
                </span>
              </ListRow>
            ))}
          </List>
          {selected ? <Review key={selected.id} proposal={selected} onDecided={() => select(null)} /> : null}
        </div>
      )}
    </Page>
  );
}

function Review({ proposal, onDecided }: { proposal: Proposal; onDecided: () => void }) {
  const knowledgeApi = useKnowledgeApi();
  const { toast } = useToast();
  const refresh = useRefreshKnowledge();
  const page = usePage(proposal.kind === "edit" ? proposal.page_id : null);
  const [busy, setBusy] = useState<"accept" | "reject" | null>(null);
  const [stale, setStale] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const decided = proposal.status !== "pending";
  const isStale = stale || proposal.status === "stale";
  const changedSince = !!page.data && proposal.base_hash !== null && page.data.content_hash !== proposal.base_hash && !decided;

  const decide = async (kind: "accept" | "reject") => {
    setBusy(kind);
    setError(null);
    try {
      if (kind === "accept") await knowledgeApi.acceptProposal(proposal.id);
      else await knowledgeApi.rejectProposal(proposal.id);
      refresh({ pageId: proposal.page_id ?? undefined, proposals: true });
      toast({ title: kind === "accept" ? "Proposal accepted" : "Proposal rejected", tone: "success" });
      onDecided();
    } catch (err) {
      if (isApiError(err, "stale_proposal")) {
        setStale(true);
        refresh({ pageId: proposal.page_id ?? undefined, proposals: true });
      } else setError(err instanceof Error ? err.message : "That did not go through. Try again.");
    } finally {
      setBusy(null);
    }
  };

  const currentText = proposal.kind === "create" ? "" : (page.data?.body_md ?? "");
  const diffReady = proposal.kind === "create" || !!page.data;

  return (
    <section aria-label="Review" className="flex min-w-0 flex-col gap-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 className="font-display text-section">{proposal.kind === "create" ? proposal.title : proposal.page_title}</h2>
          <p className="mt-1 text-small text-muted-foreground">
            {proposal.proposed_by.label} ({proposal.proposed_by.type}) proposed {proposal.kind === "create" ? "a new page" : "an edit"}{" "}
            <span className="tabular">{formatRelative(proposal.created_at)}</span>
            {proposal.kind === "edit" && proposal.page_id ? (
              <>
                {" "}
                to{" "}
                <Link href={pageHref(proposal.page_id)} className="underline underline-offset-4">
                  the page
                </Link>
              </>
            ) : null}
            .
          </p>
        </div>
        {!decided ? (
          <div className="flex items-center gap-2">
            <Button disabled={busy !== null} pending={busy === "reject"} onClick={() => void decide("reject")}>
              Reject
            </Button>
            <Button variant="primary" disabled={busy !== null || isStale} pending={busy === "accept"} onClick={() => void decide("accept")}>
              Accept
            </Button>
          </div>
        ) : (
          <Badge variant="strong">{STATUS_WORD[proposal.status]}</Badge>
        )}
      </div>

      {proposal.summary ? (
        <div className="border-l-2 border-primary pl-4">
          <p className="text-small text-muted-foreground">Why</p>
          <p className="text-body break-words">{proposal.summary}</p>
        </div>
      ) : null}

      {isStale ? (
        <Notice tone="attention" title="This proposal is out of date" live>
          The page changed after it was proposed, so accepting would overwrite newer work. Reject it, and ask the agent to propose again from the current text.
        </Notice>
      ) : changedSince ? (
        <Notice tone="attention" title="The page has changed since this was proposed">
          Accepting may be refused. Compare against the current text below before you decide.
        </Notice>
      ) : null}
      {error ? <Notice tone="danger" title={error} live /> : null}

      {proposal.kind === "edit" && page.error && !page.data ? (
        <ErrorNotice error={page.error} onRetry={() => void page.mutate()} />
      ) : !diffReady ? (
        <SkeletonRows rows={4} />
      ) : (
        <DiffView
          current={currentText}
          proposed={proposal.body_md}
          currentLabel={proposal.kind === "create" ? "No page yet" : "Current"}
          proposedLabel={`Proposed by ${proposal.proposed_by.label}`}
        />
      )}
      <p className="text-caption text-muted-foreground tabular">{formatCount(proposal.body_md.split("\n").length, "line")} proposed.</p>
    </section>
  );
}
