import { cn } from "@/lib/utils";

/**
 * Three-dot "Working" indicator: the dots breathe in turn. The default for anything in progress;
 * Spinner and ThinkingLoader exist for tight spots and agent replies. The word carries the meaning;
 * the dots stop under reduced motion.
 *
 *   <Working />                      "Working" with dots
 *   <Working label="Uploading" />    custom word
 *   <Working label="Sending" hideLabel />  dots only, word kept for screen readers
 */
export function Working({
  label = "Working",
  hideLabel = false,
  className,
  announce = true,
}: {
  label?: string;
  hideLabel?: boolean;
  className?: string;
  /** Render as role="status" so screen readers hear the word. Turn off inside buttons. */
  announce?: boolean;
}) {
  return (
    <span
      role={announce ? "status" : undefined}
      className={cn("inline-flex items-center gap-2 text-small text-muted-foreground", className)}
    >
      <WorkingDots />
      <span className={cn(hideLabel && "sr-only")}>{label}</span>
    </span>
  );
}

/** The bare dots (decorative). */
export function WorkingDots({ className }: { className?: string }) {
  return (
    <span aria-hidden="true" className={cn("inline-flex items-center gap-[3px]", className)}>
      {[0, 160, 320].map((delay) => (
        <span
          key={delay}
          className="working-dot size-[4px] rounded-full bg-current motion-reduce:animate-none motion-reduce:opacity-100"
          style={{ animationDelay: `${delay}ms` }}
        />
      ))}
    </span>
  );
}
