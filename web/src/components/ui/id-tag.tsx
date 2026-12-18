// Public ids and citation ids in the mono face with tabular figures (SPEC §8):
//   <IdTag id={handoff.public_id} />          ho_0042 -> "HO-0042"
//   <IdTag id="SRC-01-P01" tone="muted" />
//   <IdTag id={link.public_id} copyable />    adds a copy button (copies the raw id)
import { CopyButton } from "@/components/ui/copy-button";
import { formatPublicId } from "@/lib/format";
import { cn } from "@/lib/utils";

export function IdTag({
  id,
  format = true,
  tone = "accent",
  copyable = false,
  className,
}: {
  id: string;
  /** Uppercase and hyphenate for display (default). The copy button always copies `id` as given. */
  format?: boolean;
  /** Lime (citation style, the default) or muted for secondary ids. Works on every ground in both themes. */
  tone?: "accent" | "muted" | "foreground";
  copyable?: boolean;
  className?: string;
}) {
  const shown = format ? formatPublicId(id) : id;
  return (
    <span className={cn("inline-flex items-center gap-1", className)}>
      <span
        data-slot="id-tag"
        className={cn(
          "font-mono text-caption tracking-[0.02em] tabular",
          tone === "accent" && "text-accent",
          tone === "muted" && "text-muted-foreground",
          tone === "foreground" && "text-foreground",
        )}
        title={shown !== id ? id : undefined}
      >
        {shown}
      </span>
      {copyable ? <CopyButton value={id} iconOnly label={`Copy ${shown}`} size="sm" /> : null}
    </span>
  );
}
