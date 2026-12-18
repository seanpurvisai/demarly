import { describe, expect, it } from "vitest";

import { linkifyWikiLinks, parseWikiLinks, resolveWikiTarget, WIKI_MISSING_PREFIX } from "./wiki-links";
import type { PageSummary } from "./types";

const page = (id: string, title: string, slug = title.toLowerCase().replace(/\s+/g, "-")): PageSummary => ({
  id,
  parent_id: null,
  slug,
  title,
  kind: "page",
  position: 0,
  record_count: 0,
  updated_at: "2026-01-01T00:00:00Z",
  updated_by: { type: "user", label: "Owner" },
});

const pages = [page("p1", "Returns policy"), page("p2", "Shipping times"), page("p3", "FAQ", "faq")];

describe("parseWikiLinks", () => {
  it("finds plain and piped links with their offsets", () => {
    const md = "See [[Returns policy]] and [[Shipping times|delivery]].";
    const links = parseWikiLinks(md);
    expect(links.map((l) => [l.target, l.label])).toEqual([
      ["Returns policy", "Returns policy"],
      ["Shipping times", "delivery"],
    ]);
    expect(md.slice(links[0].start, links[0].end)).toBe("[[Returns policy]]");
  });

  it("drops a heading anchor from the target but keeps it in the label", () => {
    const [l] = parseWikiLinks("[[Returns policy#Refunds]]");
    expect(l.target).toBe("Returns policy");
    expect(l.label).toBe("Returns policy#Refunds");
  });

  it("ignores links inside code spans and fences", () => {
    const md = "Use `[[not a link]]` here.\n\n```\n[[also not]]\n```\n\nBut [[Real]] is.";
    expect(parseWikiLinks(md).map((l) => l.target)).toEqual(["Real"]);
  });

  it("ignores empty and unbalanced brackets", () => {
    expect(parseWikiLinks("[[]] [[ ]] [[open")).toEqual([]);
  });
});

describe("resolveWikiTarget", () => {
  it("matches by id, slug, then title ignoring case and spacing", () => {
    expect(resolveWikiTarget("p2", pages)?.id).toBe("p2");
    expect(resolveWikiTarget("faq", pages)?.id).toBe("p3");
    expect(resolveWikiTarget("  returns   POLICY ", pages)?.id).toBe("p1");
  });

  it("returns null when nothing matches", () => {
    expect(resolveWikiTarget("Warranty", pages)).toBeNull();
  });
});

describe("linkifyWikiLinks", () => {
  it("turns resolved links into links to the page and leaves code alone", () => {
    const out = linkifyWikiLinks("[[Returns policy]] and `[[Returns policy]]`", pages);
    expect(out).toBe("[Returns policy](/knowledge/p1) and `[[Returns policy]]`");
  });

  it("uses the label when given", () => {
    expect(linkifyWikiLinks("[[Shipping times|delivery]]", pages)).toBe("[delivery](/knowledge/p2)");
  });

  it("marks unresolved targets so the renderer can show them as plain text", () => {
    const out = linkifyWikiLinks("[[Warranty]]", pages);
    expect(out).toBe(`[Warranty](${WIKI_MISSING_PREFIX}Warranty)`);
  });

  it("leaves text with nested brackets alone rather than guessing", () => {
    const md = "[[FAQ|a [b] c]]";
    expect(linkifyWikiLinks(md, [page("p3", "FAQ")])).toBe(md);
  });
});
