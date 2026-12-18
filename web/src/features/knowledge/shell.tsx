"use client";

import { ArrowLeft } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";
import { useKnowledgeLive } from "./live";
import { PageDropTarget } from "./page-drop-target";
import { UploadsProvider } from "./uploads";
import "./knowledge.css";

export function KnowledgeShell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  useKnowledgeLive();
  return (
    <UploadsProvider>
      <div className="kb-shell">
        <PageDropTarget />
        {pathname !== "/knowledge" && (
          <nav className="kb-subnav" aria-label="Knowledge navigation">
            <Link href="/knowledge">
              <ArrowLeft size={15} />
              Knowledge graph
            </Link>
            <Link href="/knowledge/browse">Browse pages</Link>
            <Link href="/knowledge/proposals">Proposals</Link>
            <Link href="/knowledge/log">Change log</Link>
            <Link href="/knowledge/search">Retrieval test</Link>
          </nav>
        )}
        {children}
      </div>
    </UploadsProvider>
  );
}
