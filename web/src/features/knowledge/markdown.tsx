"use client";
// Renders page markdown: GitHub-flavoured, sanitised, with [[wiki links]] turned into links.
// Page text is untrusted (agents write it), so images are shown as links, never loaded.
import Link from "@/lib/workspace";
import { useMemo, type ReactNode } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import rehypeSanitize from "rehype-sanitize";
import remarkGfm from "remark-gfm";

import { cn } from "@/lib/utils";

import { sectionColors, sectionInk, type Ink } from "./sections";
import type { PageSummary } from "./types";
import { linkifyWikiLinks, WIKI_MISSING_PREFIX } from "./wiki-links";

const noPages: readonly PageSummary[] = [];

const components: Components = {
  h1: ({ children }) => <h2 className="mt-8 mb-3 text-section font-semibold text-foreground first:mt-0">{children}</h2>,
  h2: ({ children }) => <h3 className="mt-7 mb-2 text-body font-semibold text-foreground first:mt-0">{children}</h3>,
  h3: ({ children }) => <h4 className="mt-6 mb-2 text-body font-semibold text-foreground first:mt-0">{children}</h4>,
  h4: ({ children }) => <h5 className="mt-5 mb-1 text-small font-semibold text-foreground first:mt-0">{children}</h5>,
  h5: ({ children }) => <h6 className="mt-4 mb-1 text-small font-semibold text-foreground">{children}</h6>,
  h6: ({ children }) => <h6 className="mt-4 mb-1 text-small font-semibold text-muted-foreground">{children}</h6>,
  p: ({ children }) => <p className="my-3 text-body break-words text-foreground first:mt-0 last:mb-0">{children}</p>,
  ul: ({ children }) => <ul className="my-3 list-disc space-y-1 pl-6 text-body">{children}</ul>,
  ol: ({ children }) => <ol className="my-3 list-decimal space-y-1 pl-6 text-body">{children}</ol>,
  li: ({ children }) => <li className="break-words">{children}</li>,
  blockquote: ({ children }) => <blockquote className="my-4 border-l-2 border-primary pl-4 text-foreground">{children}</blockquote>,
  hr: () => <hr className="my-6 border-0 border-t border-rule" />,
  strong: ({ children }) => <strong className="font-semibold">{children}</strong>,
  img: ({ src, alt }) =>
    typeof src === "string" && src ? (
      <a href={src} target="_blank" rel="noopener noreferrer nofollow" className="text-accent underline underline-offset-4">
        {alt || "Image"} (opens the image)
      </a>
    ) : (
      <span className="text-muted-foreground">{alt || "Image"}</span>
    ),
  pre: ({ children }) => (
    <pre className="my-4 overflow-x-auto rounded-sm border border-rule bg-surface-muted px-3 py-2.5 text-small leading-relaxed" tabIndex={0}>
      {children}
    </pre>
  ),
  code: ({ className, children }) => (
    <code className={cn("font-mono text-[0.9em]", !className && "rounded-sm bg-surface-muted px-1 py-0.5", className)}>{children}</code>
  ),
  table: ({ children }) => (
    <div className="my-4 w-full overflow-x-auto">
      <table className="w-full border-collapse text-small">{children}</table>
    </div>
  ),
  thead: ({ children }) => <thead className="border-b border-control">{children}</thead>,
  tr: ({ children }) => <tr className="border-b border-rule">{children}</tr>,
  th: ({ children }) => <th className="px-3 py-2 text-left font-semibold whitespace-nowrap text-muted-foreground">{children}</th>,
  td: ({ children }) => <td className="px-3 py-2 align-top">{children}</td>,
};

/** The page id of an in-app "/knowledge/<id>" link, or null for any other link. */
function linkedPageId(href: string): string | null {
  const id = /^\/knowledge\/([^/?#]+)/.exec(href)?.[1];
  if (!id) return null;
  try {
    return decodeURIComponent(id);
  } catch {
    return null;
  }
}

/** Links to pages take the ink of the section they lead to. */
function NoteLink({ href = "", inks, children }: { href?: string; inks: ReadonlyMap<string, Ink>; children?: ReactNode }) {
  if (href.startsWith(WIKI_MISSING_PREFIX)) {
    return (
      <span className="border-b border-dashed border-control text-muted-foreground" title="No page has this name yet">
        {children}
      </span>
    );
  }
  if (href.startsWith("/knowledge/")) {
    const ink = inks.get(linkedPageId(href) ?? "");
    return ink ? (
      <Link href={href} className="kb-wikilink" style={{ color: sectionInk(ink) }}>
        {children}
      </Link>
    ) : (
      <Link href={href} className="text-accent underline underline-offset-4 hover:decoration-2">
        {children}
      </Link>
    );
  }
  return (
    <a href={href} target="_blank" rel="noopener noreferrer nofollow" className="text-accent underline underline-offset-4 hover:decoration-2">
      {children}
    </a>
  );
}

export function Markdown({ source, pages = noPages, className }: { source: string; pages?: readonly PageSummary[]; className?: string }) {
  const text = useMemo(() => linkifyWikiLinks(source, pages), [source, pages]);
  const renderers = useMemo<Components>(() => {
    const inks = sectionColors(pages);
    return {
      ...components,
      a: ({ href, children }) => (
        <NoteLink href={href} inks={inks}>
          {children}
        </NoteLink>
      ),
    };
  }, [pages]);
  return (
    <div className={cn("max-w-[44rem] min-w-0", className)}>
      <ReactMarkdown remarkPlugins={[remarkGfm]} rehypePlugins={[rehypeSanitize]} components={renderers}>
        {text}
      </ReactMarkdown>
    </div>
  );
}
