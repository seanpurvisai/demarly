"use client";

import { useCallback, useMemo } from "react";
import { SkeletonRows } from "@/components/ui/skeleton";
import { useApi } from "@/lib/swr";
import { KB_PATHS } from "./api";
import { ErrorNotice } from "./error-notice";
import { buildGraph, matchingPages, type GraphData } from "./graph-model";
import { GraphSearch } from "./graph-search";
import { useKbSearch } from "./hooks";
import { KnowledgeGraph } from "./knowledge-graph";
import { useWorkspace } from "./workspace-state";

export function Overview() {
  const graph = useApi<GraphData>(KB_PATHS.graph);
  const { query, setQuery, selection, select } = useWorkspace();
  const selectPage = useCallback((id: string | null) => select(id ? { id } : null), [select]);
  const search = useKbSearch(query, { limit: 12 });
  const busy = search.pending || search.isLoading;
  const hits = !query.trim() || busy || search.error ? undefined : search.data?.hits;
  const matches = useMemo(() => matchingPages(hits ?? []), [hits]);
  const data = useMemo(() => graph.data && buildGraph(graph.data), [graph.data]);
  return (
    <div className="kb-overview">
      <h1 className="sr-only">Knowledge</h1>
      {data ? (
        <KnowledgeGraph data={data} selection={selection} onSelect={selectPage} matches={matches}>
          <GraphSearch
            query={query}
            setQuery={setQuery}
            hits={hits ?? []}
            busy={busy}
            error={search.error}
            retry={() => void search.mutate()}
            onChoose={selectPage}
          />
        </KnowledgeGraph>
      ) : graph.error ? (
        <div className="kb-overview-state">
          <ErrorNotice error={graph.error} onRetry={() => void graph.mutate()} />
        </div>
      ) : (
        <div className="kb-overview-state">
          <SkeletonRows rows={6} />
        </div>
      )}
    </div>
  );
}
