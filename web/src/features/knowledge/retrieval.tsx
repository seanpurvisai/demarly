"use client";
// "What an agent will get": run a query against the same search agents use, see ranked hits with
// citation ids and scores, and copy the call an agent makes to reach the same thing.
import Link, { usePathname, useRouter, useSample, useSearchParams } from "@/lib/workspace";
import { useMemo, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { CodeBlock } from "@/components/ui/code-block";
import { Input } from "@/components/ui/input";
import { Page } from "@/components/ui/page";
import { PageHeader } from "@/components/ui/page-header";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { SkeletonRows } from "@/components/ui/skeleton";
import { Working } from "@/components/ui/working";
import { API_BASE_URL } from "@/lib/api";
import { formatCount } from "@/lib/format";

import { pageHref } from "./api";
import { CitationTag } from "./citation-tag";
import { ErrorNotice } from "./error-notice";
import { useKbSearch } from "./hooks";
import { buildAgentSnippets } from "./snippets";
import type { Hit, MatchKind } from "./types";

const MATCH_LABEL: Record<MatchKind, string> = { keyword: "Keyword", vector: "Semantic", both: "Both" };
const LIMITS = { "5": "5 results", "8": "8 results", "12": "12 results", "20": "20 results" };

export function Retrieval() {
  const sample = useSample();
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const submitted = params.get("q") ?? "";
  const [text, setText] = useState(submitted);
  const [limit, setLimit] = useState("8");

  const { data, error, isLoading, mutate } = useKbSearch(submitted, { limit: Number(limit), debounceMs: 0 });

  const run = () => {
    const q = text.trim();
    router.replace(q ? `${pathname}?q=${encodeURIComponent(q)}` : pathname, { scroll: false });
  };

  const base = sample ? "https://workspace.example.com/api" : API_BASE_URL;
  const snippets = useMemo(() => buildAgentSnippets(submitted || text, Number(limit), base), [submitted, text, limit, base]);
  const modeLabel = data ? (data.mode === "hybrid" ? "Keyword and semantic search" : "Keyword search") : null;

  return (
    <Page width="default">
      <PageHeader
        slug="Retrieval"
        title="What an agent will get"
        description="Ask the way an agent would. These are the records it receives, in this order, with the citation ids it will quote."
      />
      <div className="grid gap-8 min-[1400px]:grid-cols-[minmax(0,1fr)_24rem]">
        <section aria-label="Results" className="min-w-0">
          <form
            role="search"
            className="flex flex-wrap items-end gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              run();
            }}
          >
            <div className="min-w-56 flex-1">
              <label htmlFor="kb-query" className="mb-1.5 block text-small font-semibold">
                Query
              </label>
              <Input id="kb-query" value={text} onChange={(e) => setText(e.target.value)} placeholder="What is the refund window?" autoFocus />
            </div>
            <Select items={LIMITS} value={limit} onValueChange={(v) => setLimit(v as string)}>
              <SelectTrigger aria-label="Number of results" className="w-36 min-w-0">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {Object.entries(LIMITS).map(([v, l]) => (
                  <SelectItem key={v} value={v}>
                    {l}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <Button type="submit" variant="primary">
              Run query
            </Button>
          </form>

          <div className="mt-6" aria-live="polite">
            {!submitted ? (
              <p className="max-w-[36rem] text-small text-muted-foreground">
                Type a question or a few words. Results show the record text, where it came from and how well it matched.
              </p>
            ) : error && !data ? (
              <ErrorNotice error={error} onRetry={() => void mutate()} />
            ) : isLoading && !data ? (
              <div className="flex flex-col gap-3">
                <Working label="Searching" />
                <SkeletonRows rows={3} />
              </div>
            ) : data && data.hits.length === 0 ? (
              <p className="max-w-[36rem] text-small text-muted-foreground">
                No records matched. Try a word that appears in the page, or add a source that covers it.
              </p>
            ) : data ? (
              <>
                <p className="mb-2 text-small text-muted-foreground tabular">
                  {formatCount(data.hits.length, "record")} · {modeLabel}
                </p>
                <ol className="border-t border-rule">
                  {data.hits.map((h, i) => (
                    <HitRow key={h.id} hit={h} rank={i + 1} />
                  ))}
                </ol>
              </>
            ) : null}
          </div>
        </section>

        <aside aria-label="How an agent reaches this" className="flex min-w-0 flex-col gap-4">
          <div>
            <h2 className="font-display text-section">How an agent reaches this</h2>
            <p className="mt-1 text-small text-muted-foreground">
              Agents connected over MCP call the tool. Agents without MCP use the HTTP mirror with a link token that holds the <code className="font-mono">kb:read</code>{" "}
              scope. Make one under <Link href="/agents" className="text-accent underline underline-offset-4">Agents</Link>.
            </p>
          </div>
          <CodeBlock label="MCP tool call" code={snippets.mcp} />
          <CodeBlock label="HTTP mirror" code={snippets.curl} wrap />
          <CodeBlock label="Other mirror routes" code={snippets.mirrors} copyable={false} />
        </aside>
      </div>
    </Page>
  );
}

function HitRow({ hit, rank }: { hit: Hit; rank: number }) {
  return (
    <li className="relative border-b border-rule py-3 pr-2 pl-3 hover:bg-hover">
      <div className="mb-1 flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="w-5 text-caption text-muted-foreground tabular" aria-label={`Rank ${rank}`}>
          {rank}
        </span>
        <span className="relative z-10"><CitationTag id={hit.citation_id} /></span>
        <Badge variant={hit.match === "both" ? "accent" : "neutral"}>{MATCH_LABEL[hit.match] ?? hit.match}</Badge>
        <span className="ml-auto text-small font-semibold tabular" title="Match score">
          {hit.score.toFixed(3)}
          <span className="sr-only"> score</span>
        </span>
      </div>
      <Link href={pageHref(hit.page_id, { tab: "records", record: hit.citation_id })} className="block pl-8 after:absolute after:inset-0">
        <span className="text-small font-semibold">{hit.page_title}</span>
        {hit.heading ? <span className="text-small text-muted-foreground"> / {hit.heading}</span> : null}
        <span className="mt-0.5 block max-w-[44rem] text-small font-normal break-words text-foreground">{hit.snippet || hit.text}</span>
      </Link>
    </li>
  );
}
