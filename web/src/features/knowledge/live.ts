"use client";
// Live updates: one /events stream feeds the SWR caches (kb.source, kb.proposal, kb.page).
import { useSWRConfig } from "swr";
import { useEffect, useRef } from "react";

import { useSample } from "@/lib/workspace";
import { useEventStream, type StreamStatus } from "@/lib/sse";

import { KB_PATHS } from "./api";
import type { Proposal, Source } from "./types";

function obj(v: unknown): Record<string, unknown> | null {
  return v && typeof v === "object" && !Array.isArray(v) ? (v as Record<string, unknown>) : null;
}

/** Replace the source with the same id, or put it first. */
export function mergeSource(list: Source[] | undefined, next: Source): Source[] {
  if (!list) return [next];
  const i = list.findIndex((s) => s.id === next.id);
  if (i === -1) return [next, ...list];
  const copy = list.slice();
  copy[i] = next;
  return copy;
}

export function useKnowledgeLive(): { status: StreamStatus } {
  const { mutate } = useSWRConfig();
  const sample = useSample();
  const refreshTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useEffect(() => () => clearTimeout(refreshTimer.current), []);
  const refreshGraph = () => {
    if (refreshTimer.current !== undefined) return;
    refreshTimer.current = setTimeout(() => {
      refreshTimer.current = undefined;
      void mutate(KB_PATHS.graph);
      void mutate((key) => typeof key === "string" && key.startsWith("/knowledge/search?"));
    }, 200);
  };

  const revalidateAll = () => {
    void mutate((key) => typeof key === "string" && key.startsWith("/knowledge/"));
  };

  return useEventStream<unknown>(
    "/events",
    (e) => {
      const data = obj(e.data);
      switch (e.type) {
        case "kb.source": {
          refreshGraph();
          const source = (obj(data?.source) ?? data) as unknown as Source | null;
          if (!source?.id) return revalidateAll();
          void mutate(KB_PATHS.sources, (cur: Source[] | undefined) => mergeSource(cur, source), { revalidate: false });
          void mutate(KB_PATHS.source(source.id), source, { revalidate: false });
          if (source.status === "ready" || source.status === "failed" || source.status === "pending") {
            void mutate(KB_PATHS.tree);
            void mutate(KB_PATHS.stats);
          }
          if (source.page_id) void mutate(KB_PATHS.page(source.page_id));
          return;
        }
        case "kb.proposal": {
          void mutate((key) => typeof key === "string" && key.startsWith("/knowledge/proposals"));
          const proposal = obj(data?.proposal) as unknown as Proposal | null;
          if (proposal?.page_id) void mutate(KB_PATHS.page(proposal.page_id));
          void mutate((key) => typeof key === "string" && key.startsWith("/knowledge/log"));
          return;
        }
        case "kb.page": {
          refreshGraph();
          const page = obj(data?.page);
          void mutate(KB_PATHS.tree);
          void mutate(KB_PATHS.stats);
          if (typeof page?.id === "string") {
            void mutate(KB_PATHS.page(page.id));
            void mutate(KB_PATHS.records(page.id));
          }
          void mutate((key) => typeof key === "string" && key.startsWith("/knowledge/log"));
          return;
        }
        case "resync":
          return revalidateAll();
        default:
          return;
      }
    },
    { enabled: !sample, events: ["kb.source", "kb.proposal", "kb.page", "resync"] },
  );
}
