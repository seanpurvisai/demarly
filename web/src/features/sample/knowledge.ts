// In-memory knowledge for the public preview: the same answers as the knowledge REST routes, built
// from the sample notes. Nothing here calls the network, and every instance has its own copy.
import { ApiError } from "@/lib/api";

import { KB_PATHS, type knowledgeApi } from "../knowledge/api";
import type { GraphData, GraphEdge } from "../knowledge/graph-model";
import { buildTree, flattenTree, subtreeIds } from "../knowledge/tree";
import type {
  Hit,
  KbRecord,
  LogEntry,
  Page,
  PageSummary,
  PageUpdateBody,
  Proposal,
  Source,
} from "../knowledge/types";
import { parseWikiLinks, resolveWikiTarget } from "../knowledge/wiki-links";
import { SAMPLE_LOG, SAMPLE_NOTES, SAMPLE_PROPOSALS, SAMPLE_SOURCES, type SampleAuthor } from "./notes";

export interface SampleKnowledge {
  /** Answer an API path such as "/knowledge/pages/script", as an SWR fetcher does. */
  read: (path: string) => Promise<unknown>;
  api: typeof knowledgeApi;
  /** Every note as one Markdown file, in a `data:` URL. */
  exportUrl: () => string;
}

type Actor = PageSummary["updated_by"];
type Note = Omit<PageSummary, "record_count"> & Pick<Page, "body_md" | "source_id"> & { number: number; version: number };
type NotePatch = Omit<PageUpdateBody, "expected_hash">;

const HOUR = 3_600_000;
const YOU: Actor = { type: "user", label: "You" };
const actor = (author: SampleAuthor): Actor => (author === "You" ? YOU : { type: "agent", label: author });

const STOP_WORDS = new Set(
  "a about all an and are as at be by can do does for from have how i in is it no not of on one or our that the they this to we what when where which who will with you your".split(" "),
);

const words = (text: string): string[] => text.toLowerCase().match(/[\p{L}\p{N}]+/gu) ?? [];
const hash = (note: Note) => `${note.id}-v${note.version}`;
const missing = (what: string) => new ApiError(404, "not_found", `${what} not found.`);

function cleanTitle(title: string): string {
  const clean = title.trim();
  if (!clean || clean.length > 240) throw new ApiError(422, "validation_error", "Use a title of 1 to 240 characters.");
  return clean;
}

/** `[[id|label]]` as its label, outside code. */
function plain(markdown: string): string {
  let out = "";
  let end = 0;
  for (const link of parseWikiLinks(markdown)) {
    out += markdown.slice(end, link.start) + link.label;
    end = link.end;
  }
  return out + markdown.slice(end);
}

/** Paragraphs with their heading path, split the way the API makes records. */
function paragraphs(body: string): { heading: string | null; text: string }[] {
  const out: { heading: string | null; text: string }[] = [];
  const headings: string[] = [];
  let lines: string[] = [];
  let fence = "";
  const flush = () => {
    const text = lines.join("\n").trim();
    if (text) out.push({ heading: headings.filter(Boolean).join(" / ") || null, text });
    lines = [];
  };
  for (const line of body.split(/\r?\n/)) {
    const mark = /^ {0,3}(`{3,}|~{3,})/.exec(line)?.[1];
    const heading = /^ {0,3}(#{1,6})[ \t]+(.*)$/.exec(line);
    if (fence) {
      lines.push(line);
      if (mark?.startsWith(fence)) {
        fence = "";
        flush();
      }
    } else if (mark) {
      flush();
      fence = mark;
      lines.push(line);
    } else if (heading) {
      flush();
      headings.length = heading[1].length - 1;
      headings.push(heading[2].trim());
    } else if (line.trim()) lines.push(line);
    else flush();
  }
  flush();
  return out;
}

/** Pages sharing at least three uncommon words, at most three such edges per page. */
function relatedEdges(terms: Map<string, Set<string>>, linked: Set<string>): GraphEdge[] {
  const postings = new Map<string, string[]>();
  for (const [id, set] of terms) for (const term of set) postings.set(term, [...(postings.get(term) ?? []), id]);
  const pairs = new Map<string, { source: string; target: string; shared: number; weight: number }>();
  for (const ids of postings.values()) {
    if (ids.length > 6) continue;
    ids.sort().forEach((source, i) => {
      for (const target of ids.slice(i + 1)) {
        const key = `${source}:${target}`;
        const pair = pairs.get(key) ?? { source, target, shared: 0, weight: 0 };
        pair.shared++;
        pair.weight += Math.log1p(terms.size / ids.length);
        pairs.set(key, pair);
      }
    });
  }
  const degree = new Map<string, number>();
  const edges: GraphEdge[] = [];
  for (const [key, { source, target, shared, weight }] of [...pairs].sort(([, a], [, b]) => b.weight - a.weight)) {
    const [a, b] = [degree.get(source) ?? 0, degree.get(target) ?? 0];
    if (shared < 3 || a >= 3 || b >= 3 || linked.has(key)) continue;
    edges.push({ source, target, kind: "related", weight: Number(weight.toFixed(3)) });
    degree.set(source, a + 1).set(target, b + 1);
  }
  return edges;
}

export function createSampleKnowledge(): SampleKnowledge {
  const start = Date.now();
  const ago = (hours: number) => new Date(start - hours * HOUR).toISOString();
  const timestamp = () => new Date().toISOString();

  const notes: Note[] = [];
  let sources: Omit<Source, "page_id">[] = [];
  const log: LogEntry[] = [];
  let lastNumber = 0;
  let created = 0;
  let pasted = SAMPLE_SOURCES.length;

  const find = (id: string): Note => {
    const note = notes.find((n) => n.id === id);
    if (!note) throw missing("Page");
    return note;
  };

  function slugFor(title: string, id: string): string {
    const stem =
      title.normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "") || "page";
    let slug = stem;
    for (let n = 2; notes.some((note) => note.slug === slug && note.id !== id); n++) slug = `${stem}-${n}`;
    return slug;
  }

  const nextPosition = (parent_id: string | null) =>
    Math.max(-1, ...notes.filter((n) => n.parent_id === parent_id).map((n) => n.position)) + 1;

  function add(
    values: { id: string; title: string; body_md: string; parent_id?: string | null; source_id?: string },
    by: Actor,
    at = timestamp(),
  ): Note {
    const title = cleanTitle(values.title);
    const parent_id = values.parent_id ?? null;
    if (parent_id) find(parent_id);
    const note: Note = {
      id: values.id,
      title,
      parent_id,
      body_md: values.body_md,
      source_id: values.source_id ?? null,
      slug: slugFor(title, values.id),
      kind: values.source_id ? "source" : "page",
      position: nextPosition(parent_id),
      number: ++lastNumber,
      version: 1,
      updated_at: at,
      updated_by: by,
    };
    notes.push(note);
    return note;
  }

  function save(note: Note, patch: NotePatch, by: Actor) {
    const title = patch.title === undefined ? note.title : cleanTitle(patch.title);
    const parent_id = patch.parent_id === undefined ? note.parent_id : patch.parent_id;
    if (parent_id) {
      find(parent_id);
      if (subtreeIds(tree(), note.id).has(parent_id)) {
        throw new ApiError(400, "bad_request", "A page cannot move below itself.");
      }
    }
    const position = patch.position ?? (parent_id === note.parent_id ? note.position : nextPosition(parent_id));
    const slug = title === note.title ? note.slug : slugFor(title, note.id);
    const body_md = patch.body_md ?? note.body_md;
    Object.assign(note, { title, parent_id, position, slug, body_md, updated_at: timestamp(), updated_by: by });
    note.version++;
  }

  function remove(note: Note) {
    notes.splice(notes.indexOf(note), 1);
    // Children move to the top level, as they do in the product.
    for (const child of notes) {
      if (child.parent_id !== note.id) continue;
      child.parent_id = null;
      child.version++;
    }
  }

  function record(
    action: string,
    by: Actor,
    { note, text = null, at = timestamp() }: { note?: Note; text?: string | null; at?: string } = {},
  ) {
    log.unshift({
      id: `log-${log.length + 1}`,
      action,
      page_id: note?.id ?? null,
      page_title: note?.title ?? null,
      actor: { ...by },
      note: text,
      created_at: at,
    });
  }

  function records(note: Note): KbRecord[] {
    const source = sources.find((s) => s.id === note.source_id);
    const prefix = source?.citation_prefix ?? `PG-${String(note.number).padStart(2, "0")}`;
    return paragraphs(note.body_md).map(({ heading, text }, i) => ({
      id: `${note.id}-${i + 1}`,
      citation_id: `${prefix}-P${String(i + 1).padStart(2, "0")}`,
      page_id: note.id,
      page_title: note.title,
      heading,
      text,
      ordinal: i + 1,
    }));
  }

  const summary = (note: Note): PageSummary => ({
    id: note.id,
    parent_id: note.parent_id,
    slug: note.slug,
    title: note.title,
    kind: note.kind,
    position: note.position,
    record_count: records(note).length,
    updated_at: note.updated_at,
    updated_by: { ...note.updated_by },
  });

  const tree = () => notes.map(summary);

  /** Ids of the other notes this one links to. */
  const targets = (note: Note, pages: PageSummary[]) =>
    new Set(
      parseWikiLinks(note.body_md)
        .map(({ target }) => resolveWikiTarget(target, pages)?.id)
        .filter((id): id is string => id !== undefined && id !== note.id),
    );

  function page(note: Note): Page {
    const pages = tree();
    const backlinks = notes
      .filter((n) => targets(n, pages).has(note.id))
      .map(({ id, title }) => ({ id, title }))
      .sort((a, b) => a.title.localeCompare(b.title));
    return { ...summary(note), body_md: note.body_md, content_hash: hash(note), source_id: note.source_id, backlinks };
  }

  function graph(): GraphData {
    const pages = tree();
    const edges: GraphEdge[] = [];
    for (const note of notes) {
      if (note.parent_id) edges.push({ source: note.parent_id, target: note.id, kind: "contains", weight: 1 });
      for (const target of targets(note, pages)) edges.push({ source: note.id, target, kind: "link", weight: 1 });
    }
    const linked = new Set(edges.map((e) => [e.source, e.target].sort().join(":")));
    const terms = new Map(
      notes.map((n) => [n.id, new Set(words(plain(n.body_md)).filter((w) => w.length > 3 && !STOP_WORDS.has(w)))]),
    );
    edges.push(...relatedEdges(terms, linked));
    const nodes = pages.map(({ id, kind, title, slug, record_count, updated_at, parent_id }) => ({
      id, kind, title, slug, record_count, updated_at, parent_id,
      degree: edges.filter((e) => e.source === id || e.target === id).length,
    }));
    return { nodes, edges };
  }

  function search(query: string, limit: number): Hit[] {
    const asked = [...new Set(words(query))];
    const useful = asked.filter((w) => !STOP_WORDS.has(w));
    const terms = useful.length ? useful : asked;
    const matches = (text: string) => {
      const found = words(text);
      return terms.filter((t) => found.some((w) => w.startsWith(t) || (w.length > 3 && t.startsWith(w))));
    };
    const hits: Hit[] = [];
    for (const r of notes.flatMap(records)) {
      const text = plain(r.text);
      const inText = matches(text);
      const anywhere = matches(`${r.page_title} ${r.heading ?? ""} ${text}`);
      if (!anywhere.length || anywhere.length * 2 < terms.length) continue;
      const phrase = words(text).join(" ").includes(asked.join(" "));
      const score = (0.5 * inText.length + 0.2 * anywhere.length) / terms.length + (phrase ? 0.3 : 0);
      const at = inText.length ? text.toLowerCase().indexOf(inText[0]) : 0;
      const from = at > 48 ? text.indexOf(" ", at - 48) + 1 : 0;
      hits.push({ ...r, score, match: "keyword", snippet: text.slice(from, from + 200).trim() });
    }
    return hits.sort((a, b) => b.score - a.score || a.citation_id.localeCompare(b.citation_id)).slice(0, limit);
  }

  const source = (s: Omit<Source, "page_id">): Source => ({ ...s, page_id: notes.find((n) => n.source_id === s.id)?.id ?? null });
  const findSource = (id: string) => {
    const found = sources.find((s) => s.id === id);
    if (!found) throw missing("Source");
    return found;
  };
  const addSource = (id: string, number: number, title: string, text: string, created_at: string) => {
    sources.unshift({
      id, number, title, created_at,
      citation_prefix: `SRC-${String(number).padStart(2, "0")}`,
      filename: null,
      mime: "text/plain",
      bytes: new TextEncoder().encode(text).length,
      status: "ready",
      error: null,
    });
  };

  // Seed this instance, oldest entries first so the log reads newest first.
  for (const s of SAMPLE_SOURCES) {
    const from = SAMPLE_NOTES.find((n) => n.id === s.page_id)!;
    addSource(s.id, s.number, from.title, from.body_md, ago(from.hoursAgo));
  }
  for (const { author, hoursAgo, ...values } of SAMPLE_NOTES) {
    add({ ...values, source_id: SAMPLE_SOURCES.find((s) => s.page_id === values.id)?.id }, actor(author), ago(hoursAgo));
  }
  const proposals: Omit<Proposal, "page_title">[] = SAMPLE_PROPOSALS.map(({ author, hoursAgo, ...p }) => ({
    ...p,
    kind: p.page_id ? "edit" : "create",
    base_hash: p.page_id ? hash(find(p.page_id)) : null,
    proposed_by: { type: "agent", id: null, label: author },
    created_at: ago(hoursAgo),
    decided_at: p.status === "pending" ? null : ago(hoursAgo - 0.5),
  }));
  const history: { hoursAgo: number; action: string; author: SampleAuthor; page_id?: string | null; text?: string }[] = [
    ...SAMPLE_NOTES.map(({ id, author, hoursAgo }) => ({
      hoursAgo, author, page_id: id, action: find(id).source_id ? "source.ingested" : "page.updated",
    })),
    ...SAMPLE_LOG.map(({ note: text, ...entry }) => ({ ...entry, text, action: "note.appended" })),
    ...SAMPLE_PROPOSALS.flatMap(({ hoursAgo, author, page_id, status, summary: text }) => [
      { hoursAgo, author, page_id, text, action: "proposal.created" },
      ...(status === "pending" ? [] : [{ hoursAgo: hoursAgo - 0.5, author: "You" as const, page_id, text, action: `proposal.${status}` }]),
    ]),
  ];
  for (const { action, author, page_id, text, hoursAgo } of history.sort((a, b) => b.hoursAgo - a.hoursAgo)) {
    record(action, actor(author), { note: page_id ? find(page_id) : undefined, text, at: ago(hoursAgo) });
  }

  const proposal = (p: Omit<Proposal, "page_title">): Proposal => ({
    ...p,
    proposed_by: { ...p.proposed_by },
    page_title: notes.find((n) => n.id === p.page_id)?.title ?? p.title,
  });

  function decide(id: string, status: "accepted" | "rejected"): Proposal {
    const p = proposals.find((candidate) => candidate.id === id);
    if (!p) throw missing("Proposal");
    if (p.status === status) return proposal(p);
    const stale = () => new ApiError(409, "stale_proposal", "The page changed after this proposal was created.");
    if (p.status === "stale" && status === "accepted") throw stale();
    if (p.status !== "pending") throw new ApiError(409, "proposal_decided", "This proposal has already been decided.");
    const by: Actor = { type: "agent", label: p.proposed_by.label };
    const current = notes.find((n) => n.id === p.page_id);
    const outdated = status === "accepted" && p.kind === "edit" && (!current || hash(current) !== p.base_hash);
    if (status === "accepted" && !outdated) {
      if (current) save(current, { title: p.title, body_md: p.body_md }, by);
      else p.page_id = add({ id: `note-${++created}`, title: p.title, body_md: p.body_md }, by).id;
    }
    p.status = outdated ? "stale" : status;
    p.decided_at = timestamp();
    record(`proposal.${p.status}`, YOU, { note: notes.find((n) => n.id === p.page_id), text: p.summary });
    if (outdated) throw stale();
    return proposal(p);
  }

  const api: typeof knowledgeApi = {
    tree: async () => tree(),
    stats: async () => ({
      pages: notes.length,
      records: notes.flatMap(records).length,
      sources: sources.length,
      embeddings_enabled: false,
    }),
    sources: async () => sources.map(source),
    getPage: async (id) => page(find(id)),
    createPage: async ({ title, parent_id, body_md = "" }) => {
      const note = add({ id: `note-${++created}`, title, parent_id, body_md }, YOU);
      record("page.created", YOU, { note });
      return page(note);
    },
    updatePage: async (id, { expected_hash, ...patch }) => {
      const note = find(id);
      if (expected_hash !== hash(note)) {
        throw new ApiError(409, "hash_mismatch", "The page has changed.", { current_hash: hash(note) });
      }
      if (Object.values(patch).some((value) => value !== undefined)) {
        save(note, patch, YOU);
        record("page.updated", YOU, { note });
      }
      return page(note);
    },
    deletePage: async (id) => {
      const note = find(id);
      record("page.deleted", YOU, { note });
      remove(note);
    },
    records: async (id) => records(find(id)),
    createTextSource: async (title, text) => {
      if (!text.trim()) throw new ApiError(422, "validation_error", "Add some text.");
      const name = cleanTitle(title);
      const id = `source-${++pasted}`;
      addSource(id, pasted, name, text, timestamp());
      const note = add({ id: `note-${++created}`, title: name, body_md: text, source_id: id }, YOU);
      record("source.ingested", YOU, { note, text: name });
      return [source(findSource(id))];
    },
    retrySource: async () => {
      throw new ApiError(501, "preview_only", "Preparing a source again is not available in this preview.");
    },
    deleteSource: async (id) => {
      const found = findSource(id);
      const note = notes.find((n) => n.source_id === id);
      record("source.deleted", YOU, { note, text: found.title });
      if (note) remove(note);
      sources = sources.filter((s) => s !== found);
    },
    search: async (q, limit = 8) => ({ hits: search(q, Math.min(limit, 50)), mode: "keyword" }),
    proposals: async (status) =>
      proposals
        .filter((p) => !status || p.status === status)
        .sort((a, b) => b.created_at.localeCompare(a.created_at))
        .map(proposal),
    acceptProposal: async (id) => decide(id, "accepted"),
    rejectProposal: async (id) => decide(id, "rejected"),
    log: async (limit = 100) => log.slice(0, limit).map((entry) => ({ ...entry, actor: { ...entry.actor } })),
  };

  async function read(path: string): Promise<unknown> {
    const [pathname, query = ""] = path.split("?");
    const params = new URLSearchParams(query);
    const limit = Number(params.get("limit")) || undefined;
    switch (pathname) {
      case KB_PATHS.tree:
        return api.tree();
      case KB_PATHS.graph:
        return graph();
      case KB_PATHS.stats:
        return api.stats();
      case KB_PATHS.sources:
        return api.sources();
      case KB_PATHS.proposals():
        return api.proposals(params.get("status") ?? undefined);
      case "/knowledge/log":
        return api.log(limit);
      case "/knowledge/search":
        return api.search(params.get("q") ?? "", limit);
    }
    const [, kind, encoded, rest] = /^\/knowledge\/(pages|sources)\/([^/]+)(\/records)?$/.exec(pathname) ?? [];
    if (kind === "pages") return rest ? api.records(decodeURIComponent(encoded)) : api.getPage(decodeURIComponent(encoded));
    if (kind === "sources" && !rest) return source(findSource(decodeURIComponent(encoded)));
    throw missing("Sample data");
  }

  function exportUrl(): string {
    const text = flattenTree(buildTree(tree()))
      .map((node) => `# ${node.page.title}\n\n${plain(find(node.page.id).body_md).trim()}`)
      .join("\n\n---\n\n");
    // encodeURIComponent throws on half of a surrogate pair, and this runs while a page renders.
    return `data:text/markdown;charset=utf-8,${encodeURIComponent(text.replace(/\p{Cs}/gu, "\uFFFD"))}`;
  }

  return { read, api, exportUrl };
}
