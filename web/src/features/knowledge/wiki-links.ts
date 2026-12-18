// [[wiki links]]: parsing, resolving against the page list, and rewriting to markdown links.
import type { PageSummary } from "./types";

export interface WikiLink {
  /** Text between the brackets, before any "|" (heading anchors after "#" are dropped). */
  target: string;
  /** What the reader sees: the "|label" if given, else the target. */
  label: string;
  /** Offsets of the whole `[[...]]` in the source. */
  start: number;
  end: number;
}

const WIKI_RE = /\[\[([^\[\]\n]+?)\]\]/g;
const CODE_RE = /(```[\s\S]*?```|~~~[\s\S]*?~~~|`[^`\n]*`)/g;

/** Run `fn` on the parts of `md` that are not fenced or inline code. Offsets are relative to each part. */
function mapOutsideCode(md: string, fn: (text: string, offset: number) => string): string {
  let offset = 0;
  return md
    .split(CODE_RE)
    .map((part, i) => {
      const start = offset;
      offset += part.length;
      return i % 2 === 1 ? part : fn(part, start);
    })
    .join("");
}

function parseInner(inner: string): { target: string; label: string } | null {
  const pipe = inner.indexOf("|");
  const rawTarget = (pipe >= 0 ? inner.slice(0, pipe) : inner).trim();
  const rawLabel = pipe >= 0 ? inner.slice(pipe + 1).trim() : "";
  const hash = rawTarget.indexOf("#");
  const target = (hash >= 0 ? rawTarget.slice(0, hash) : rawTarget).trim();
  if (!target) return null;
  return { target, label: rawLabel || rawTarget };
}

/** Every wiki link outside code, in order. */
export function parseWikiLinks(md: string): WikiLink[] {
  const out: WikiLink[] = [];
  mapOutsideCode(md, (text, offset) => {
    for (const m of text.matchAll(WIKI_RE)) {
      const parsed = parseInner(m[1]);
      if (!parsed) continue;
      const start = offset + (m.index ?? 0);
      out.push({ ...parsed, start, end: start + m[0].length });
    }
    return text;
  });
  return out;
}

function norm(s: string): string {
  return s.trim().toLowerCase().replace(/\s+/g, " ");
}

function slugify(s: string): string {
  return norm(s).replace(/[^\p{L}\p{N}]+/gu, "-").replace(/^-+|-+$/g, "");
}

/** Find the page a link names: by id, then slug, then title (case and spacing ignored). */
export function resolveWikiTarget(target: string, pages: readonly PageSummary[]): PageSummary | null {
  const t = target.trim();
  if (!t) return null;
  const n = norm(t);
  const s = slugify(t);
  return (
    pages.find((p) => p.id === t) ??
    pages.find((p) => p.slug === t || p.slug.toLowerCase() === n) ??
    pages.find((p) => norm(p.title) === n) ??
    (s ? pages.find((p) => slugify(p.title) === s || slugify(p.slug) === s) : undefined) ??
    null
  );
}

export const WIKI_MISSING_PREFIX = "#wiki-missing:";

function escapeLabel(label: string): string {
  return label.replace(/[\\\[\]]/g, (c) => `\\${c}`);
}

/**
 * Rewrite `[[Target|label]]` into ordinary markdown: a link to `/knowledge/<id>` when the page
 * exists, or a `#wiki-missing:` link the renderer shows as plain unresolved text.
 */
export function linkifyWikiLinks(md: string, pages: readonly PageSummary[]): string {
  return mapOutsideCode(md, (text) =>
    text.replace(WIKI_RE, (whole, inner: string) => {
      const parsed = parseInner(inner);
      if (!parsed) return whole;
      const page = resolveWikiTarget(parsed.target, pages);
      const label = escapeLabel(parsed.label);
      if (page) return `[${label}](/knowledge/${encodeURIComponent(page.id)})`;
      return `[${label}](${WIKI_MISSING_PREFIX}${encodeURIComponent(parsed.target)})`;
    }),
  );
}
