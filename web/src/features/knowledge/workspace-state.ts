"use client";
// State shared by every knowledge screen for as long as the Knowledge layout stays mounted: unsaved
// drafts, and the graph's selection, search, view and connection filters. Note text never goes into
// browser storage.
import { createContext, useCallback, useContext, useState } from "react";

import type { EdgeKind } from "./graph-model";
import type { GraphView } from "./graph-viewport";

/** Unsaved text with the version it started from, so saving still sends the right `expected_hash`. */
export type Draft = { body: string; base: string; baseBody: string };

export function useWorkspaceState() {
  const [drafts, setDrafts] = useState<ReadonlyMap<string, Draft>>(() => new Map());
  const [selection, select] = useState<{ id: string } | null>(null);
  const [query, setQuery] = useState("");
  const [view, setView] = useState<GraphView>("3d");
  const [enabled, setEnabled] = useState<ReadonlySet<EdgeKind>>(() => new Set(["link", "contains", "derived", "related"]));

  /** Keep a draft, or forget it when called without one. */
  const storeDraft = useCallback((id: string, draft?: Draft) => {
    setDrafts((prev) => {
      if (!draft && !prev.has(id)) return prev;
      const next = new Map(prev);
      if (draft) next.set(id, draft);
      else next.delete(id);
      return next;
    });
  }, []);

  return { drafts, storeDraft, selection, select, query, setQuery, view, setView, enabled, setEnabled };
}

export const WorkspaceContext = createContext<ReturnType<typeof useWorkspaceState> | null>(null);

export function useWorkspace() {
  const state = useContext(WorkspaceContext);
  if (!state) throw new Error("useWorkspace must be used inside <KnowledgeShell>.");
  return state;
}
