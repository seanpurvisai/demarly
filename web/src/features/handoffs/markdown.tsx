"use client";
// Markdown for agent and orchestrator text. It is untrusted: sanitised, and images are shown as
// links, never loaded. Headings stay small so a long reply does not shout inside a register entry.
import ReactMarkdown, { type Components } from "react-markdown";
import rehypeSanitize from "rehype-sanitize";
import remarkGfm from "remark-gfm";

import { cn } from "@/lib/utils";

const components: Components = {
  h1: ({ children }) => <h3 className="mt-5 mb-2 text-body font-semibold first:mt-0">{children}</h3>,
  h2: ({ children }) => <h3 className="mt-5 mb-2 text-body font-semibold first:mt-0">{children}</h3>,
  h3: ({ children }) => <h4 className="mt-4 mb-1 text-body font-semibold first:mt-0">{children}</h4>,
  h4: ({ children }) => <h5 className="mt-4 mb-1 text-small font-semibold first:mt-0">{children}</h5>,
  h5: ({ children }) => <h6 className="mt-3 mb-1 text-small font-semibold first:mt-0">{children}</h6>,
  h6: ({ children }) => <h6 className="mt-3 mb-1 text-small font-semibold text-muted-foreground first:mt-0">{children}</h6>,
  p: ({ children }) => <p className="my-2 text-body break-words first:mt-0 last:mb-0">{children}</p>,
  ul: ({ children }) => <ul className="my-2 list-disc space-y-1 pl-6 text-body">{children}</ul>,
  ol: ({ children }) => <ol className="my-2 list-decimal space-y-1 pl-6 text-body">{children}</ol>,
  li: ({ children }) => <li className="break-words">{children}</li>,
  blockquote: ({ children }) => <blockquote className="my-3 border-l-2 border-primary pl-4">{children}</blockquote>,
  hr: () => <hr className="my-4 border-0 border-t border-rule" />,
  strong: ({ children }) => <strong className="font-semibold">{children}</strong>,
  a: ({ href, children }) => (
    <a href={href ?? ""} target="_blank" rel="noopener noreferrer nofollow" className="text-accent underline underline-offset-4 hover:decoration-2">
      {children}
    </a>
  ),
  img: ({ src, alt }) =>
    typeof src === "string" && src ? (
      <a href={src} target="_blank" rel="noopener noreferrer nofollow" className="text-accent underline underline-offset-4">
        {alt || "Image"} (opens the image)
      </a>
    ) : (
      <span className="text-muted-foreground">{alt || "Image"}</span>
    ),
  pre: ({ children }) => (
    <pre className="my-3 overflow-x-auto rounded-sm border border-rule bg-surface-muted px-3 py-2.5 text-small leading-relaxed" tabIndex={0}>
      {children}
    </pre>
  ),
  code: ({ className, children }) => (
    <code className={cn("font-mono text-[0.9em]", !className && "rounded-sm bg-surface-muted px-1 py-0.5", className)}>{children}</code>
  ),
  table: ({ children }) => (
    <div className="my-3 w-full overflow-x-auto">
      <table className="w-full border-collapse text-small">{children}</table>
    </div>
  ),
  thead: ({ children }) => <thead className="border-b border-control">{children}</thead>,
  tr: ({ children }) => <tr className="border-b border-rule">{children}</tr>,
  th: ({ children }) => <th className="px-3 py-2 text-left font-semibold whitespace-nowrap text-muted-foreground">{children}</th>,
  td: ({ children }) => <td className="px-3 py-2 align-top">{children}</td>,
};

export function RichText({ source, className }: { source: string; className?: string }) {
  return (
    <div className={cn("max-w-[46rem] min-w-0 text-foreground", className)}>
      <ReactMarkdown remarkPlugins={[remarkGfm]} rehypePlugins={[rehypeSanitize]} components={components}>
        {source}
      </ReactMarkdown>
    </div>
  );
}
