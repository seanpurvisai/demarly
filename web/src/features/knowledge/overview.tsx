"use client";

import { Download, FolderTree, History } from "lucide-react";
import Link from "next/link";
import { useCallback, useMemo, useState } from "react";
import { Page } from "@/components/ui/page";
import { SkeletonRows } from "@/components/ui/skeleton";
import { formatCount } from "@/lib/format";
import { useApi } from "@/lib/swr";
import { KB_PATHS, exportAllUrl } from "./api";
import { ErrorNotice } from "./error-notice";
import { buildGraph, matchingPages, type GraphData } from "./graph-model";
import { GraphSearch } from "./graph-search";
import { useKbSearch, useProposals, useSources } from "./hooks";
import { KnowledgeGraph } from "./knowledge-graph";
import { PasteTextDialog } from "./paste-dialog";
import { UploadPanel } from "./upload-panel";
import { SourceList } from "./source-list";
import type { Source } from "./types";

export function Overview() {
  const graph = useApi<GraphData>(KB_PATHS.graph);
  const sources = useSources();
  const proposals = useProposals("pending");
  const [pasting, setPasting] = useState(false);
  const [pasted, setPasted] = useState<Source[]>([]);
  const [query, setQuery] = useState("");
  const [selection, setSelection] = useState<{ id: string } | null>(null);
  const selectPage = useCallback((id: string | null) => setSelection(id ? { id } : null), []);
  const search = useKbSearch(query, { limit: 12 });
  const busy = search.pending || search.isLoading;
  const hits = !query.trim() || busy || search.error ? undefined : search.data?.hits;
  const matches = useMemo(() => matchingPages(hits ?? []), [hits]);
  const data = useMemo(() => graph.data && buildGraph(graph.data), [graph.data]);
  return (
    <Page width="full" className="kb-overview">
      <header className="kb-header">
        <div>
          <h1>Knowledge</h1>
          <div className="kb-counts">
            {data && <span>{formatCount(data.nodes.length, "page")}</span>}
            {sources.data && <Link href="/knowledge/browse#sources">{formatCount(sources.data.length, "source")}</Link>}
            <Link href="/knowledge/proposals">
              {proposals.data ? formatCount(proposals.data.length, "proposal") + " to review" : "Review proposals"}
            </Link>
          </div>
        </div>
        <nav aria-label="Knowledge tools">
          <Link href="/knowledge/browse">
            <FolderTree />
            Browse pages
          </Link>
          <Link href="/knowledge/log">
            <History />
            Change log
          </Link>
          <a href={exportAllUrl()} download>
            <Download />
            Export
          </a>
        </nav>
      </header>
      <UploadPanel onPasteText={() => setPasting(true)} />
      {pasted.length > 0 && (
        <div className="kb-pasted" aria-live="polite">
          <SourceList sources={pasted.map((s) => sources.data?.find((current) => current.id === s.id) ?? s)} />
          <button onClick={() => setPasted([])}>Dismiss pasted sources</button>
        </div>
      )}
      <GraphSearch
        query={query}
        setQuery={setQuery}
        hits={hits ?? []}
        busy={busy}
        error={search.error}
        retry={() => void search.mutate()}
        onChoose={selectPage}
      />
      {data ? (
        <KnowledgeGraph data={data} selection={selection} onSelect={selectPage} matches={matches} />
      ) : graph.error ? (
        <ErrorNotice error={graph.error} onRetry={() => void graph.mutate()} />
      ) : (
        <SkeletonRows rows={6} />
      )}
      <PasteTextDialog
        open={pasting}
        onOpenChange={setPasting}
        onCreated={(next) => setPasted((previous) => [...next, ...previous])}
      />
    </Page>
  );
}
