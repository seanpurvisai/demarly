"use client";
// The knowledge workspace: file explorer, open tabs and the current page, note or graph.
import {
  Download,
  FileText,
  FlaskConical,
  FolderTree,
  GitPullRequestArrow,
  History,
  Network,
  PanelLeft,
  X,
} from "lucide-react";
import Link, { usePathname, useRouter } from "@/lib/workspace";
import { useEffect, useMemo, useRef, useState, useSyncExternalStore, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";

import { pageHref } from "./api";
import { useExportUrl } from "./client";
import { useTree } from "./hooks";
import { useKnowledgeLive } from "./live";
import { PageDropTarget } from "./page-drop-target";
import { Rail, selectedPageId } from "./rail";
import { sectionColors, sectionInk } from "./sections";
import type { PageSummary } from "./types";
import { UploadsProvider } from "./uploads";
import { WorkspaceContext, useWorkspaceState } from "./workspace-state";
import "./section-colors.css";
import "./knowledge.css";
import "./workspace.css";

const TOOLS = [
  { href: "/knowledge/browse", label: "Browse pages", icon: FolderTree },
  { href: "/knowledge/proposals", label: "Proposals", icon: GitPullRequestArrow },
  { href: "/knowledge/log", label: "Change log", icon: History },
  { href: "/knowledge/search", label: "Retrieval test", icon: FlaskConical },
];

/** Below this width the explorer is a drawer. Keep in step with workspace.css. */
const NARROW = "(max-width: 1000px)";

function subscribeNarrow(onChange: () => void) {
  if (!window.matchMedia) return () => undefined;
  const query = window.matchMedia(NARROW);
  query.addEventListener("change", onChange);
  return () => query.removeEventListener("change", onChange);
}
const isNarrow = () => !!window.matchMedia?.(NARROW).matches;

function Workspace({ children }: { children: ReactNode }) {
  const exportAllUrl = useExportUrl();
  const state = useWorkspaceState();
  const { drafts, storeDraft } = state;
  const pathname = usePathname() ?? "/knowledge";
  const router = useRouter();
  const selected = selectedPageId(pathname);
  const { data: pages } = useTree();
  const colors = useMemo(() => sectionColors(pages ?? []), [pages]);

  const [tabs, setTabs] = useState<string[]>(selected ? [selected] : []);
  const [previous, setPrevious] = useState(pathname);
  const [collapsed, setCollapsed] = useState(false);
  const [drawer, setDrawer] = useState(false);
  const [discarding, setDiscarding] = useState<PageSummary | null>(null);
  const strip = useRef<HTMLElement>(null);
  const explorer = useRef<HTMLElement>(null);
  const toggle = useRef<HTMLButtonElement>(null);

  const narrow = useSyncExternalStore(subscribeNarrow, isNarrow, () => false);
  const drawerOpen = narrow && drawer;
  const activeTool = TOOLS.find((tool) => tool.href === pathname);

  if (previous !== pathname) {
    setPrevious(pathname);
    setDrawer(false);
    if (selected && !tabs.includes(selected)) setTabs([...tabs, selected]);
  }
  // Pages that were deleted, here or by an agent, drop out of the strip.
  const open = tabs.flatMap((id) => pages?.find((p) => p.id === id) ?? []);

  const unsaved = [...drafts.keys()].some((id) => !pages || pages.some((p) => p.id === id));
  useEffect(() => {
    if (!unsaved) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [unsaved]);

  useEffect(() => {
    strip.current?.querySelector('[aria-current="page"]')?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [pathname, pages]);

  useEffect(() => {
    if (!drawerOpen) return;
    const opener = toggle.current;
    explorer.current?.querySelector<HTMLElement>(".kb-close-drawer")?.focus();
    return () => opener?.focus();
  }, [drawerOpen]);

  const closeTab = (id: string) => {
    if (selected === id) {
      const i = open.findIndex((p) => p.id === id);
      const next = open[i + 1] ?? open[i - 1];
      router.push(next ? pageHref(next.id) : "/knowledge");
    }
    setTabs(tabs.filter((tab) => tab !== id));
  };

  return (
    <WorkspaceContext.Provider value={state}>
      <div
        className="kb-shell"
        data-collapsed={collapsed}
        data-drawer={drawerOpen}
        onKeyDown={(event) => {
          // Dialogs opened from the explorer bubble here through React; they handle their own Escape.
          if (event.key === "Escape" && event.currentTarget.contains(event.target as Node)) setDrawer(false);
        }}
      >
        <PageDropTarget showUploads={() => narrow ? setDrawer(true) : setCollapsed(false)} />
        {drawerOpen && (
          <button
            type="button"
            className="kb-scrim"
            aria-label="Dismiss explorer"
            tabIndex={-1}
            onClick={() => setDrawer(false)}
          />
        )}
        <aside
          ref={explorer}
          id="kb-explorer"
          className="kb-explorer"
          aria-label="Knowledge explorer"
          onClick={(event) => {
            if ((event.target as Element).closest("a")) setDrawer(false);
          }}
        >
          <Rail tools={TOOLS} close={() => setDrawer(false)} />
        </aside>
        <div className="kb-workspace" inert={drawerOpen}>
          <div className="kb-tabbar">
            <Button
              ref={toggle}
              size="icon-sm"
              variant="ghost"
              aria-label="File explorer"
              aria-expanded={narrow ? drawerOpen : !collapsed}
              aria-controls="kb-explorer"
              title="Toggle file explorer"
              onClick={() => (narrow ? setDrawer(!drawer) : setCollapsed(!collapsed))}
            >
              <PanelLeft aria-hidden="true" />
            </Button>
            <nav ref={strip} className="kb-tabs" aria-label="Open knowledge tabs">
              <div>
                <Link href="/knowledge" aria-current={pathname === "/knowledge" ? "page" : undefined}>
                  <Network size={15} aria-hidden="true" />
                  Graph view
                </Link>
              </div>
              {open.map((page) => {
                const dirty = drafts.has(page.id);
                return (
                  <div key={page.id}>
                    <Link
                      href={pageHref(page.id, dirty ? { tab: "edit" } : {})}
                      aria-current={selected === page.id ? "page" : undefined}
                      title={page.title}
                    >
                      <FileText style={{ color: sectionInk(colors.get(page.id)) }} size={15} aria-hidden="true" />
                      <span>{page.title}</span>
                      {dirty && (
                        <i className="kb-dirty" title="Unsaved changes">
                          <span className="sr-only">Unsaved changes</span>
                        </i>
                      )}
                    </Link>
                    <button
                      type="button"
                      aria-label={`Close ${page.title}`}
                      onClick={() => (dirty ? setDiscarding(page) : closeTab(page.id))}
                    >
                      <X size={14} aria-hidden="true" />
                    </button>
                  </div>
                );
              })}
              {activeTool && (
                <div>
                  <Link href={activeTool.href} aria-current="page">
                    <activeTool.icon size={15} aria-hidden="true" />
                    {activeTool.label}
                  </Link>
                </div>
              )}
            </nav>
            <a href={exportAllUrl()} download title="Export knowledge" aria-label="Export knowledge">
              <Download size={16} aria-hidden="true" />
            </a>
          </div>
          {/* Keyed so every page starts at the top. Drafts and graph state live in the workspace. */}
          <div className="kb-pane" key={pathname}>
            {children}
          </div>
        </div>
      </div>
      <ConfirmDialog
        open={discarding !== null}
        onOpenChange={(next) => {
          if (!next) setDiscarding(null);
        }}
        title={`Discard changes to "${discarding?.title ?? ""}"?`}
        description="Your unsaved edits to this page will be lost."
        confirmLabel="Discard changes"
        destructive
        onConfirm={() => {
          if (!discarding) return;
          storeDraft(discarding.id);
          closeTab(discarding.id);
        }}
      />
    </WorkspaceContext.Provider>
  );
}

export function KnowledgeShell({ children }: { children: ReactNode }) {
  useKnowledgeLive();
  return (
    <UploadsProvider>
      <Workspace>{children}</Workspace>
    </UploadsProvider>
  );
}
