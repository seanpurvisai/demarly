// Shared shell for every cockpit route. Foundation-owned: features add pages under their own
// route folders and never edit this file (SPEC §2, §3).
import { cookies } from "next/headers";
import type { ReactNode } from "react";

import { AppShell } from "@/components/shell/app-shell";
import { RAIL_COOKIE } from "@/components/shell/constants";
import { NeedsYouSync } from "@/features/desk";

export default async function AppLayout({ children }: { children: ReactNode }) {
  // Next 16: cookies() is async. Reading it makes these routes render per request, which is
  // what a live cockpit wants anyway.
  const collapsed = (await cookies()).get(RAIL_COOKIE)?.value === "collapsed";
  return (
    <AppShell initialCollapsed={collapsed}>
      {/* Keeps the top-bar "Needs you" count and the Desk lists live on every page. */}
      <NeedsYouSync />
      {children}
    </AppShell>
  );
}
