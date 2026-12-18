// Monospace block for endpoints, tokens shown once, JSON, logs and MCP snippets.
//   <CodeBlock label="MCP endpoint" code={`${base}/mcp/l/${link.public_id}`} />
// Long lines scroll horizontally; set `wrap` for prose-like output (logs).
import { CopyButton } from "@/components/ui/copy-button";
import { cn } from "@/lib/utils";

export function CodeBlock({
  code,
  label,
  copyable = true,
  wrap = false,
  className,
  maxHeight = "24rem",
}: {
  code: string;
  /** Short caption shown above the code (sentence case). */
  label?: string;
  copyable?: boolean;
  wrap?: boolean;
  className?: string;
  maxHeight?: string;
}) {
  return (
    <figure data-slot="code-block" className={cn("overflow-hidden rounded-lg border border-rule bg-surface-muted", className)}>
      {label || copyable ? (
        <figcaption className="flex min-h-9 items-center justify-between gap-2 border-b border-rule bg-surface/60 pr-1 pl-3">
          <span className="text-caption font-medium text-muted-foreground">{label}</span>
          {copyable ? <CopyButton value={code} size="sm" /> : null}
        </figcaption>
      ) : null}
      <pre
        className={cn("overflow-auto px-3 py-2.5 text-small leading-relaxed text-foreground focus-visible:outline-offset-[-2px]", wrap ? "break-words whitespace-pre-wrap" : "whitespace-pre")}
        style={{ maxHeight }}
        tabIndex={0}
      >
        <code>{code}</code>
      </pre>
    </figure>
  );
}
