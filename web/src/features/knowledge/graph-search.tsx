"use client";

import { Search, X } from "lucide-react";
import { useState } from "react";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { Working } from "@/components/ui/working";
import { CitationTag } from "./citation-tag";
import { ErrorNotice } from "./error-notice";
import type { Hit } from "./types";

export function GraphSearch({
  query,
  setQuery,
  hits,
  busy,
  error,
  retry,
  onChoose,
}: {
  query: string;
  setQuery: (s: string) => void;
  hits: readonly Hit[];
  busy: boolean;
  error: unknown;
  retry: () => void;
  onChoose: (id: string) => void;
}) {
  const [open, setOpen] = useState(false);
  return (
    <div
      className="kb-search"
      onBlur={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget)) setOpen(false);
      }}
      onKeyDown={(e) => {
        if (e.key === "Escape") {
          e.currentTarget.querySelector("input")?.focus();
          setOpen(false);
        }
        if (e.key === "ArrowDown" || e.key === "ArrowUp") {
          const results = [...e.currentTarget.querySelectorAll<HTMLButtonElement>("[data-hit]")];
          if (!results.length) return;
          e.preventDefault();
          const index = results.indexOf(document.activeElement as HTMLButtonElement);
          const next = e.key === "ArrowDown" ? index + 1 : (index <= 0 ? results.length : index) - 1;
          results[next % results.length].focus();
        }
      }}
    >
      <Search className="kb-search-icon" size={18} aria-hidden="true" />
      <Input
        type="text"
        role="searchbox"
        aria-label="Search knowledge records"
        placeholder="Search pages and passages…"
        maxLength={500}
        value={query}
        onChange={(e) => {
          setQuery(e.target.value);
          setOpen(true);
        }}
        onFocus={() => setOpen(true)}
      />
      {query && (
        <Button
          className="kb-clear"
          variant="ghost"
          size="icon-sm"
          aria-label="Clear search"
          onClick={() => setQuery("")}
        >
          <X />
        </Button>
      )}
      {open && query.trim() && (
        <div className="kb-results" aria-label="Ranked search results">
          {error ? (
            <ErrorNotice error={error} onRetry={retry} />
          ) : busy ? (
            <Working label="Searching records" />
          ) : hits.length === 0 ? (
            <p>No matching records.</p>
          ) : (
            hits.map((h) => (
              <button
                key={h.id}
                data-hit=""
                onClick={() => {
                  onChoose(h.page_id);
                  setOpen(false);
                }}
              >
                <span>
                  <CitationTag id={h.citation_id} copyable={false} />
                  <strong>{h.page_title}</strong>
                </span>
                <small>{h.snippet || h.text}</small>
              </button>
            ))
          )}
        </div>
      )}
    </div>
  );
}
