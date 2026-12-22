"use client";

import { ArrowUpRight, BookOpen, MessagesSquare, Network, Plug } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState, type ReactNode } from "react";
import { SWRConfig } from "swr";

import { BrandMark } from "@/components/shell/brand";
import { ThemeSwitch } from "@/components/theme/theme-switch";
import { buttonVariants } from "@/components/ui/button";
import { PRODUCT_NAME } from "@/lib/brand";
import { SampleContext } from "@/lib/workspace";

import { createSampleDesk } from "./desk";
import { createSampleKnowledge } from "./knowledge";

const views = [
  { href: "/dev/map", label: "Agent map", icon: Network },
  { href: "/dev/desk", label: "Group chat", icon: MessagesSquare },
  { href: "/dev/connectors", label: "Connections", icon: Plug },
  { href: "/dev/knowledge", label: "Knowledge", icon: BookOpen },
];

function createWorkspace() {
  const desk = createSampleDesk();
  const notes = createSampleKnowledge();
  return {
    clients: { desk: desk.api, knowledge: notes.api, exportUrl: notes.exportUrl },
    swr: {
      provider: () => new Map(),
      fetcher: (path: string) => path.startsWith("/knowledge/") ? notes.read(path) : desk.read(path),
      revalidateOnFocus: false, revalidateOnReconnect: false, dedupingInterval: 0, shouldRetryOnError: false,
    },
  };
}

export function DemoWorkspace({ children }: { children: ReactNode }) {
  const path = usePathname();
  const [workspace] = useState(createWorkspace);
  return (
    <SampleContext.Provider value={workspace.clients}>
      <SWRConfig value={workspace.swr}>
        <div className="flex h-dvh flex-col overflow-hidden">
          <header className="flex shrink-0 flex-wrap items-center justify-between gap-x-3 gap-y-2 border-b border-rule bg-surface px-3 py-2 sm:px-5 lg:px-7 lg:py-3">
            <div className="inline-flex items-center gap-2 font-brand text-xl">
              <BrandMark size={26} />
              <span className="hidden sm:inline">{PRODUCT_NAME}</span>
              <span className="rounded-full bg-selected px-2.5 py-1 font-sans text-caption font-medium text-muted-foreground">
                Demo
              </span>
            </div>
            <nav aria-label="Demo workspace" className="order-last grid w-full grid-cols-4 gap-0.5 rounded-xl bg-sunken p-1 lg:order-none lg:flex lg:w-auto">
              {views.map(({ href, icon: Icon, label }) => (
                <Link key={href} href={href} aria-current={path === href || path.startsWith(href + "/") ? "page" : undefined}
                  className="flex min-h-9 items-center justify-center gap-1.5 rounded-lg px-0.5 text-caption font-medium whitespace-nowrap text-muted-foreground transition-colors hover:text-foreground aria-[current=page]:bg-surface aria-[current=page]:text-foreground aria-[current=page]:shadow-[var(--elev-sm)] max-sm:flex-col max-sm:gap-0.5 max-sm:py-1 max-[380px]:text-[11px] sm:px-3 sm:text-small">
                  <Icon aria-hidden="true" size={16} />{label}
                </Link>
              ))}
            </nav>
            <div className="flex items-center gap-2">
              <div className="hidden w-36 xl:block"><ThemeSwitch /></div>
              <div className="xl:hidden"><ThemeSwitch compact side="bottom" /></div>
              <Link href="/agents" prefetch={false} className={buttonVariants({ variant: "secondary", size: "sm" })}>
                Your agents <ArrowUpRight aria-hidden="true" />
              </Link>
            </div>
          </header>
          <main className="min-h-0 flex-1 overflow-y-auto" id="main">{children}</main>
        </div>
      </SWRConfig>
    </SampleContext.Provider>
  );
}
