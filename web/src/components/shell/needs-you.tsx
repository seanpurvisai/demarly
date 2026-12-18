"use client";
// The top bar's "Needs you" slot. Hidden until a feature sets a count above zero.
// The Desk / orchestration feature owns the number:
//
//   import { useNeedsYouCount } from "@/components/shell/needs-you";
//   useNeedsYouCount(pendingApprovals.length + questions.length, "/desk?view=needs-you");
//
// Only one feature should drive it. Pass null to hide.
import { TriangleAlert } from "lucide-react";
import Link from "next/link";
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";

type NeedsYouState = { count: number | null; href: string };
type NeedsYouApi = NeedsYouState & { set: (count: number | null, href?: string) => void };

const DEFAULT_HREF = "/desk";
const NeedsYouContext = createContext<NeedsYouApi | null>(null);

export function NeedsYouProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<NeedsYouState>({ count: null, href: DEFAULT_HREF });
  const set = useCallback(
    (count: number | null, href?: string) => setState({ count, href: href ?? DEFAULT_HREF }),
    [],
  );
  const value = useMemo<NeedsYouApi>(() => ({ ...state, set }), [state, set]);
  return <NeedsYouContext.Provider value={value}>{children}</NeedsYouContext.Provider>;
}

export function useNeedsYou(): NeedsYouApi {
  const ctx = useContext(NeedsYouContext);
  if (!ctx) throw new Error("useNeedsYou must be used inside the app shell.");
  return ctx;
}

/** Drive the top-bar count from a feature. Clears itself when the component unmounts. */
export function useNeedsYouCount(count: number | null | undefined, href?: string) {
  const ctx = useContext(NeedsYouContext);
  const set = ctx?.set;
  useEffect(() => {
    if (!set) return;
    set(count ?? null, href);
    return () => set(null);
  }, [set, count, href]);
}

/** Rendered by the shell's top bar. */
export function NeedsYouSlot({ className }: { className?: string }) {
  const ctx = useContext(NeedsYouContext);
  if (!ctx || !ctx.count || ctx.count <= 0) return null;
  return (
    <Link
      href={ctx.href}
      className={cn(
        "press inline-flex h-7 items-center gap-1.5 rounded-full bg-attention-soft pr-1 pl-2.5 text-small font-medium text-attention hover:bg-hover pointer-coarse:h-11",
        className,
      )}
    >
      <TriangleAlert className="size-4" aria-hidden="true" />
      <span>Needs you</span>
      <Badge variant="count">{ctx.count}</Badge>
    </Link>
  );
}
