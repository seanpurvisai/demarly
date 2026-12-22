import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { isApiError } from "@/lib/api";

import { KB_PATHS } from "../knowledge/api";
import { buildGraph, type GraphData } from "../knowledge/graph-model";
import { sectionColors } from "../knowledge/sections";
import type { KbStats, LogEntry, Page, PageSummary, SearchResponse } from "../knowledge/types";
import { parseWikiLinks, resolveWikiTarget } from "../knowledge/wiki-links";
import { createSampleKnowledge } from "./knowledge";
import { SAMPLE_NOTES, SAMPLE_PROPOSALS } from "./notes";

const REQUIRED = {
  "discovery-call": "Northside Studio — Discovery Call",
  script: "Copy-Paste Guy — Reel Script",
  outliers: "Top Performing Reels",
  outreach: "Outreach Playbook",
  launch: "Production Checklist",
};
const QUOTE = "I copy notes between tabs all day.";

const fetchSpy = vi.fn(() => Promise.reject(new Error("no network")));
beforeEach(() => vi.stubGlobal("fetch", fetchSpy));
afterEach(() => {
  expect(fetchSpy).not.toHaveBeenCalled();
  vi.unstubAllGlobals();
});

const exported = (url: string) => decodeURIComponent(url.slice(url.indexOf(",") + 1));
const failure = (promise: Promise<unknown>) => promise.then(() => expect.fail("expected a rejection"), (err: unknown) => err);

describe("sample notes", () => {
  it("has the linked notes, and every wiki link resolves", async () => {
    const { api } = createSampleKnowledge();
    const pages = await api.tree();
    expect(pages.length).toBeGreaterThanOrEqual(25);
    expect(pages.length).toBeLessThanOrEqual(40);
    expect(Object.fromEntries(pages.filter((p) => p.id in REQUIRED).map((p) => [p.id, p.title]))).toEqual(REQUIRED);
    expect((await api.getPage("discovery-call")).body_md).toContain(QUOTE);
    for (const body of [...SAMPLE_NOTES, ...SAMPLE_PROPOSALS].map((n) => n.body_md)) {
      for (const { target } of parseWikiLinks(body)) expect(resolveWikiTarget(target, pages)?.id).toBe(target);
    }
  });

  it("gives each section its own colour, with no private or external details", async () => {
    const pages = await createSampleKnowledge().api.tree();
    const roots = pages.filter((p) => !p.parent_id);
    const colors = sectionColors(pages);
    expect(new Set(roots.map((p) => colors.get(p.id))).size).toBe(roots.length);
    expect(JSON.stringify([SAMPLE_NOTES, SAMPLE_PROPOSALS])).not.toMatch(/https?:|www\.|\S@\S|!\[/);
  });
});

describe("read", () => {
  it("answers every knowledge route", async () => {
    const { read } = createSampleKnowledge();
    const tree = (await read(KB_PATHS.tree)) as PageSummary[];
    const stats = (await read(KB_PATHS.stats)) as KbStats;
    expect(stats).toMatchObject({ pages: tree.length, sources: 2 });
    expect(stats.records).toBe(tree.reduce((sum, p) => sum + p.record_count, 0));

    const page = (await read(KB_PATHS.page("script"))) as Page;
    expect(page.backlinks.map((b) => b.id)).toContain("discovery-call");
    expect(await read(KB_PATHS.records("script"))).toHaveLength(page.record_count);

    expect(await read(KB_PATHS.sources)).toHaveLength(2);
    expect(await read(KB_PATHS.source("source-1"))).toMatchObject({ page_id: "call-transcript", citation_prefix: "SRC-01" });
    expect(await read(KB_PATHS.proposals("pending"))).toHaveLength(2);
    expect(await read(KB_PATHS.proposals())).toHaveLength(4);

    const log = (await read(KB_PATHS.log(10))) as LogEntry[];
    expect(log).toHaveLength(10);
    expect(log.map((e) => e.created_at)).toEqual(log.map((e) => e.created_at).sort().reverse());
  });

  it("returns a connected graph the graph view accepts as it is", async () => {
    const data = (await createSampleKnowledge().read(KB_PATHS.graph)) as GraphData;
    const built = buildGraph(data);
    expect(built.edges).toHaveLength(data.edges.length);
    expect(new Map(built.nodes.map((n) => [n.id, n.degree]))).toEqual(new Map(data.nodes.map((n) => [n.id, n.degree])));
    expect(new Set(data.edges.map((e) => e.kind))).toEqual(new Set(["contains", "link", "related"]));
    expect(Math.min(...data.nodes.map((n) => n.degree))).toBeGreaterThan(1);
  });

  it("ranks the customer quote first and honours the limit", async () => {
    const { read } = createSampleKnowledge();
    const { hits, mode } = (await read(`/knowledge/search?q=${encodeURIComponent(QUOTE)}&limit=5`)) as SearchResponse;
    expect(mode).toBe("keyword");
    expect(hits).toHaveLength(5);
    expect(hits[0].text).toContain(QUOTE.slice(0, -1));
    for (const hit of hits) expect(hit.snippet).not.toContain("[[");
    expect(((await read("/knowledge/search?q=zzzz&limit=5")) as SearchResponse).hits).toEqual([]);
  });

  it("rejects unknown pages and paths with a 404", async () => {
    const { read } = createSampleKnowledge();
    for (const path of [KB_PATHS.page("nope"), KB_PATHS.source("nope"), "/knowledge/export", "/agents"]) {
      expect(await failure(read(path))).toMatchObject({ status: 404, code: "not_found" });
    }
  });
});

describe("changes", () => {
  it("creates, edits, renames, moves and deletes notes", async () => {
    const { api, read } = createSampleKnowledge();
    const made = await api.createPage({ title: " New idea ", parent_id: "research", body_md: "See [[script]]." });
    expect(made).toMatchObject({ title: "New idea", slug: "new-idea", parent_id: "research", record_count: 1 });
    expect((await api.getPage("script")).backlinks).toContainEqual({ id: made.id, title: "New idea" });

    const edited = await api.updatePage(made.id, { title: "Better idea", body_md: "One\n\nTwo", expected_hash: made.content_hash });
    expect(edited).toMatchObject({ title: "Better idea", slug: "better-idea", record_count: 2, updated_by: { label: "You" } });
    const moved = await api.updatePage(made.id, { parent_id: null, expected_hash: edited.content_hash });
    expect(moved.parent_id).toBeNull();
    expect(((await read(KB_PATHS.log(1))) as LogEntry[])[0]).toMatchObject({ action: "page.updated", page_id: made.id });

    await api.deletePage("discovery-call");
    expect(await failure(api.getPage("discovery-call"))).toMatchObject({ status: 404 });
    expect((await api.getPage("call-transcript")).parent_id).toBeNull();
  });

  it("refuses an outdated edit, an empty title and a move below itself", async () => {
    const { api } = createSampleKnowledge();
    const { content_hash: old } = await api.getPage("sales");
    const { content_hash: expected_hash } = await api.updatePage("sales", { body_md: "New", expected_hash: old });
    const conflict = await failure(api.updatePage("sales", { body_md: "Late", expected_hash: old }));
    expect(isApiError(conflict, "hash_mismatch")).toBe(true);
    expect(conflict).toMatchObject({ status: 409, details: { current_hash: expected_hash } });
    expect(await failure(api.updatePage("sales", { title: " ", expected_hash }))).toMatchObject({ status: 422 });
    expect(await failure(api.updatePage("sales", { parent_id: "outreach", expected_hash }))).toMatchObject({ status: 400 });
    expect(await api.getPage("sales")).toMatchObject({ title: "Sales", body_md: "New", parent_id: null });
  });

  it("accepts, rejects and refuses proposals", async () => {
    const { api } = createSampleKnowledge();
    for (const p of await api.proposals("pending")) {
      if (p.page_id) expect(p.body_md).not.toBe((await api.getPage(p.page_id)).body_md);
    }
    await api.acceptProposal("proposal-1");
    expect((await api.getPage("script")).body_md).toContain("You decide what ships.");
    const added = await api.acceptProposal("proposal-2");
    expect((await api.getPage(added.page_id!)).title).toBe("Five Tabs — Carousel Outline");
    expect(await failure(api.rejectProposal("proposal-2"))).toMatchObject({ code: "proposal_decided" });

    const later = createSampleKnowledge().api;
    await later.updatePage("script", { body_md: "Mine", expected_hash: (await later.getPage("script")).content_hash });
    expect(await failure(later.acceptProposal("proposal-1"))).toMatchObject({ code: "stale_proposal" });
    expect((await later.getPage("script")).body_md).toBe("Mine");
  });

  it("turns pasted text into a source and its note, and rejects a retry", async () => {
    const { api } = createSampleKnowledge();
    const [source] = await api.createTextSource("Second call", "First.\n\nSecond.");
    expect(source).toMatchObject({ status: "ready", citation_prefix: "SRC-03", filename: null });
    expect((await api.records(source.page_id!)).map((r) => r.citation_id)).toEqual(["SRC-03-P01", "SRC-03-P02"]);
    expect(await failure(api.retrySource(source.id))).toMatchObject({ code: "preview_only" });
    await api.deleteSource(source.id);
    expect(await api.sources()).toHaveLength(2);
    expect(await failure(api.getPage(source.page_id!))).toMatchObject({ status: 404 });
  });

  it("keeps instances apart, even when a caller changes what it was given", async () => {
    const [a, b] = [createSampleKnowledge(), createSampleKnowledge()];
    const page = await a.api.getPage("script");
    page.updated_by.label = "Changed";
    page.backlinks.length = 0;
    expect((await a.api.getPage("script")).updated_by.label).toBe("Dot");
    await a.api.updatePage("script", { body_md: "Only here", expected_hash: page.content_hash });
    expect((await b.api.getPage("script")).body_md).toContain(QUOTE);
  });
});

it("exports the notes as one Markdown file", async () => {
  const { api, exportUrl } = createSampleKnowledge();
  expect(exportUrl()).toMatch(/^data:text\/markdown;charset=utf-8,/);
  const text = exported(exportUrl());
  for (const title of Object.values(REQUIRED)) expect(text).toContain(`# ${title}\n`);
  expect(text).not.toContain("[[");
  await api.createPage({ title: "Half \ud83d", body_md: "Added" });
  expect(exported(exportUrl())).toContain("Added");
});
