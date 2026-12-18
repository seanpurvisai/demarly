// Status as word + glyph (SPEC §8) on a soft tinted pill (affectUI clean badge). Feed it the raw
// API value:
//
//   <StatusPill status={agent.status} />                  "Ready" with a check, green
//   <StatusPill status={handoff.state} variant="plain" />  no fill, for dense rows
//   <StatusPill status="working" label="Working on HO-0042" />
//
// Vocabularies and the mapping live in src/lib/status.ts. Unknown values still render, muted,
// with their own words, so a new API state never breaks the UI.
import { WorkingDots } from "@/components/ui/working";
import { getStatusMeta, TONE_SOFT, TONE_TEXT } from "@/lib/status";
import { cn } from "@/lib/utils";

export function StatusPill({
  status,
  label,
  variant = "outline",
  animate = true,
  className,
}: {
  status: string | null | undefined;
  /** Override the word (keep it sentence case). */
  label?: string;
  /** "outline" (default) is the tinted pill; "plain" is glyph + word only, for dense rows. */
  variant?: "outline" | "plain";
  /** Live states (working, processing) show moving dots instead of a static glyph. */
  animate?: boolean;
  className?: string;
}) {
  const meta = getStatusMeta(status);
  const Glyph = meta.glyph;
  return (
    <span
      data-slot="status-pill"
      data-status={status ?? undefined}
      data-tone={meta.tone}
      className={cn(
        "inline-flex shrink-0 items-center gap-1.5 text-caption font-medium whitespace-nowrap",
        variant === "outline" && "h-5.5 rounded-full px-2",
        variant === "outline" && TONE_SOFT[meta.tone],
        TONE_TEXT[meta.tone],
        className,
      )}
    >
      {meta.live && animate ? (
        <WorkingDots className="w-3.5 justify-center" />
      ) : (
        <Glyph className="size-3.5 shrink-0" strokeWidth={2.25} aria-hidden="true" />
      )}
      <span>{label ?? meta.label}</span>
    </span>
  );
}
