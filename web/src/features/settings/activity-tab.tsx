"use client";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { List, ListRow } from "@/components/ui/list";
import { SkeletonRows } from "@/components/ui/skeleton";
import { formatDateTime, formatRelative } from "@/lib/format";
import { useApi } from "@/lib/swr";

import { agentsApi } from "@/features/agents/api";
import { activitySummary } from "@/features/agents/contract";
import { ErrorNotice, actionMessage } from "@/features/agents/error-notice";
import type { ActivityItem, ActivityPage } from "@/features/agents/types";

const PAGE = 50;

/** Newest first, one row per `seq`. */
export function mergeActivity(...lists: ActivityItem[][]): ActivityItem[] {
  const bySeq = new Map<number, ActivityItem>();
  for (const list of lists) for (const item of list) bySeq.set(item.seq, item);
  return [...bySeq.values()].sort((a, b) => b.seq - a.seq);
}

export function ActivityTab({ live, streaming }: { live: ActivityItem[]; streaming: boolean }) {
  const first = useApi<ActivityPage>(`/activity?limit=${PAGE}`, { revalidateOnFocus: false });
  const [older, setOlder] = useState<ActivityItem[]>([]);
  const [more, setMore] = useState<boolean | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);

  if (first.error && !first.data) {
    return <ErrorNotice error={first.error} what="activity" onRetry={() => void first.mutate()} retrying={first.isValidating} />;
  }
  if (first.isLoading || !first.data) return <SkeletonRows rows={6} />;

  const items = mergeActivity(first.data.items, older, live);
  const hasMore = more ?? first.data.has_more;
  const oldestLoaded = Math.min(...first.data.items.map((i) => i.seq), ...older.map((i) => i.seq));

  const loadMore = async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const page = await agentsApi.activity({ before: oldestLoaded, limit: PAGE });
      setOlder((o) => mergeActivity(o, page.items));
      setMore(page.has_more);
    } catch (err) {
      setLoadError(actionMessage(err));
    } finally {
      setLoading(false);
    }
  };

  if (items.length === 0) {
    return <EmptyState size="inline" title="Nothing has happened yet" description="Connecting an agent, making a token or a call to the connection will show up here as it happens." />;
  }

  return (
    <div className="flex flex-col gap-3">
      <p className="text-caption text-muted-foreground" aria-live="polite">
        {streaming ? "Updating live." : "Live updates are paused. Reload to catch up."}
      </p>
      <List aria-label="Activity">
        {items.map((item) => {
          const s = activitySummary(item);
          return (
            <ListRow key={item.seq} className="items-start py-2.5">
              <span className="w-28 shrink-0 text-caption text-muted-foreground tabular" title={formatDateTime(item.created_at)}>
                {formatRelative(item.created_at)}
              </span>
              <span className="min-w-0 flex-1">
                <span className="block font-semibold">{s.title}</span>
                <span className="block truncate text-caption font-normal text-muted-foreground">
                  {item.actor_type}
                  {s.detail ? ` · ${s.detail}` : ""}
                </span>
              </span>
            </ListRow>
          );
        })}
      </List>
      {loadError ? <p className="text-small font-semibold text-danger">{loadError}</p> : null}
      {hasMore ? (
        <div>
          <Button variant="secondary" onClick={loadMore} pending={loading}>
            Load older activity
          </Button>
        </div>
      ) : (
        <p className="text-caption text-muted-foreground">That is everything.</p>
      )}
    </div>
  );
}
