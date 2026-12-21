"use client";
// The cockpit frame: a sunken frame holding the left rail and, beside it, the main canvas as one
// rounded panel (top bar with workspace name + "Needs you" slot, API banner, the page). Feature
// pages render inside <main> on `bg-background`; they never import or edit this file.
import { Menu } from "lucide-react";
import { useState, type ReactNode } from "react";

import { ApiStatusBanner } from "@/components/shell/api-status";
import { BrandMark } from "@/components/shell/brand";
import { NeedsYouProvider, NeedsYouSlot } from "@/components/shell/needs-you";
import { Rail, RAIL_WIDTH, RAIL_WIDTH_COLLAPSED } from "@/components/shell/rail";
import { ThemeSwitch } from "@/components/theme/theme-switch";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetTitle } from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import { RAIL_COOKIE } from "@/components/shell/constants";
import { useMe } from "@/lib/me";

function rememberCollapsed(collapsed: boolean) {
  document.cookie = `${RAIL_COOKIE}=${collapsed ? "collapsed" : "expanded"}; path=/; max-age=31536000; samesite=lax`;
}

function WorkspaceName() {
  const { me, error, isLoading } = useMe();
  if (isLoading) return <Skeleton className="h-3 w-28" />;
  if (error || !me) return null;
  const name = me.workspace?.name ?? me.user.name ?? me.user.email;
  if (!name) return null;
  return (
    <p className="truncate text-small font-medium text-foreground" title={me.user.email || undefined}>
      {name}
    </p>
  );
}

export function AppShell({ children, initialCollapsed = false }: { children: ReactNode; initialCollapsed?: boolean }) {
  const [collapsed, setCollapsed] = useState(initialCollapsed);
  const [mobileOpen, setMobileOpen] = useState(false);
  const { error, mutate, isValidating } = useMe();

  const toggle = () => {
    const next = !collapsed;
    setCollapsed(next);
    rememberCollapsed(next);
  };

  return (
    <NeedsYouProvider>
      <a
        href="#main"
        className="sr-only z-[70] rounded-sm bg-overlay px-4 py-2 text-small font-medium shadow-lg focus:not-sr-only focus:fixed focus:top-2 focus:left-2"
      >
        Skip to content
      </a>
      <div className="flex h-dvh overflow-hidden bg-sunken">
        <aside
          aria-label="Navigation"
          className="hidden shrink-0 bg-sunken transition-[width] duration-[var(--duration-slow)] ease-out md:block"
          style={{ width: collapsed ? RAIL_WIDTH_COLLAPSED : RAIL_WIDTH }}
        >
          <Rail collapsed={collapsed} onToggle={toggle} />
        </aside>

        <Sheet open={mobileOpen} onOpenChange={setMobileOpen}>
          <SheetContent side="left" className="w-[min(18rem,85vw)] border-rule bg-sunken" aria-label="Navigation">
            <SheetTitle className="sr-only">Navigation</SheetTitle>
            <Rail collapsed={false} showToggle={false} onNavigate={() => setMobileOpen(false)} />
          </SheetContent>
        </Sheet>

        <div className="flex min-w-0 flex-1 flex-col md:py-2 md:pr-2">
          <div className="flex min-h-0 flex-1 flex-col overflow-hidden bg-background md:rounded-2xl md:border md:border-rule md:shadow-[var(--elev-sm)]">
            <header className="flex h-14 shrink-0 items-center gap-3 border-b border-rule px-4 md:px-7">
              <Button
                variant="ghost"
                size="icon"
                className="-ml-2 md:hidden"
                aria-label="Open navigation"
                onClick={() => setMobileOpen(true)}
              >
                <Menu aria-hidden="true" />
              </Button>
              <BrandMark size={20} className="md:hidden" />
              <div className="min-w-0 flex-1">
                <WorkspaceName />
              </div>
              <NeedsYouSlot />
              <ThemeSwitch compact side="bottom" className="md:hidden" />
            </header>
            <ApiStatusBanner error={error} onRetry={() => void mutate()} retrying={isValidating} />
            <main id="main" tabIndex={-1} className="min-h-0 flex-1 overflow-y-auto outline-none">
              {children}
            </main>
          </div>
        </div>
      </div>
    </NeedsYouProvider>
  );
}
