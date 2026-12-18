import { StatusPill } from "@/components/ui/status-pill";
import { AgentLogo } from "./agent-logo";
import type { ProductIdentity } from "./products";
import { cn } from "@/lib/utils";

/** An agent's name with its status beside it. Reuse anywhere an agent is named (handoff rows, pickers). */
export function AgentName({
  name,
  status,
  className,
  statusVariant = "plain",
  ...identity
}: ProductIdentity & {
  name: string;
  status?: string | null;
  className?: string;
  statusVariant?: "plain" | "outline";
}) {
  return (
    <span className={cn("inline-flex min-w-0 items-center gap-2", className)}>
      <AgentLogo {...identity} size={26} />
      <span className="truncate font-semibold text-foreground">{name}</span>
      {status ? <StatusPill status={status} variant={statusVariant} /> : null}
    </span>
  );
}
