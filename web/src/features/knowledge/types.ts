// Types for the knowledge REST contract (docs/build/API-wave1.md §2). Keep these identical to the contract.

export type SourceStatus = "pending" | "processing" | "ready" | "failed";

export interface Source {
  id: string;
  number: number;
  citation_prefix: string; // e.g. "SRC-07"
  title: string;
  filename: string | null;
  mime: string | null;
  bytes: number | null;
  status: SourceStatus;
  error: string | null;
  page_id: string | null;
  created_at: string;
}

export type PageKind = "page" | "source" | "index";

export interface PageSummary {
  id: string;
  parent_id: string | null;
  slug: string;
  title: string;
  kind: PageKind;
  position: number;
  record_count: number;
  updated_at: string;
  updated_by: { type: "user" | "link" | "agent" | "system"; label: string };
}

export interface Page extends PageSummary {
  body_md: string;
  content_hash: string;
  source_id: string | null;
  backlinks: { id: string; title: string }[];
}

export interface KbRecord {
  id: string;
  citation_id: string; // e.g. "SRC-07-P03"
  page_id: string;
  page_title: string;
  heading: string | null;
  text: string;
  ordinal: number;
}

export type MatchKind = "keyword" | "vector" | "both";

export interface Hit extends KbRecord {
  score: number;
  match: MatchKind;
  snippet: string;
}

export interface SearchResponse {
  hits: Hit[];
  mode: "keyword" | "hybrid";
}

export type ProposalStatus = "pending" | "accepted" | "rejected" | "stale";

export interface Proposal {
  id: string;
  kind: "edit" | "create";
  page_id: string | null;
  page_title: string;
  title: string;
  body_md: string;
  base_hash: string | null;
  summary: string;
  status: ProposalStatus;
  proposed_by: { type: "link" | "agent" | "user"; id: string | null; label: string };
  created_at: string;
  decided_at: string | null;
}

export interface LogEntry {
  id: string;
  action: string;
  page_id: string | null;
  page_title: string | null;
  actor: { type: string; label: string };
  note: string | null;
  created_at: string;
}

export interface KbStats {
  pages: number;
  records: number;
  sources: number;
  embeddings_enabled: boolean;
}

export interface PageCreateBody {
  title: string;
  parent_id?: string | null;
  body_md?: string;
}

export interface PageUpdateBody {
  title?: string;
  body_md?: string;
  parent_id?: string | null;
  position?: number;
  expected_hash: string;
}

/** Events on the `tenant` topic. */
export interface KbSourceEvent {
  source: Source;
}
export interface KbProposalEvent {
  proposal: Proposal;
}
export interface KbPageEvent {
  page: PageSummary;
}
