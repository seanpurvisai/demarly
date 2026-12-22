"use client";
// The page tree in the rail: collapsible, keyboard navigable (WAI-ARIA tree pattern), with a
// marker per kind and a record count per page.
//
//   Up / Down  move between visible rows      Home / End  first / last row
//   Right      open, or step into the first child
//   Left       close, or step out to the parent
//   Enter      open the page
import { ChevronRight, Folder, FolderOpen, FileInput, FileText, ListTree, type LucideIcon } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useRef, useState, type KeyboardEvent, type MouseEvent } from "react";

import { cn } from "@/lib/utils";

import { pageHref } from "./api";
import { sectionColors, sectionInk } from "./sections";
import { flattenTree, visibleNodes, type TreeNode } from "./tree";
import type { PageKind } from "./types";

export const KIND_META: Record<PageKind, { label: string; glyph: LucideIcon }> = {
  page: { label: "Page", glyph: FileText },
  source: { label: "Source", glyph: FileInput },
  index: { label: "Index", glyph: ListTree },
};

export function PageTree({
  roots,
  selectedId,
  ancestors,
}: {
  roots: TreeNode[];
  selectedId: string | null;
  /** Ids above the selected page; they open by default so the selection is never hidden. */
  ancestors: readonly string[];
}) {
  const router = useRouter();
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const [focusId, setFocusId] = useState<string | null>(null);
  const rowRefs = useRef(new Map<string, HTMLDivElement>());
  useEffect(() => {
    if (selectedId) rowRefs.current.get(selectedId)?.scrollIntoView({ block: "nearest" });
  }, [selectedId]);
  const ancestorSet = useMemo(() => new Set(ancestors), [ancestors]);

  const colors = useMemo(() => sectionColors(flattenTree(roots).map((n) => n.page)), [roots]);
  const isOpen = (n: TreeNode) => open[n.page.id] ?? (ancestorSet.has(n.page.id) || n.page.id === selectedId);
  const rows = visibleNodes(roots, isOpen);
  const tabbableId =
    rows.find((r) => r.page.id === focusId)?.page.id ?? rows.find((r) => r.page.id === selectedId)?.page.id ?? rows[0]?.page.id;

  const focusRow = (node: TreeNode | undefined) => {
    if (!node) return;
    setFocusId(node.page.id);
    rowRefs.current.get(node.page.id)?.focus();
  };

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>, node: TreeNode, index: number) => {
    if (e.target !== e.currentTarget) return;
    const hasKids = node.children.length > 0;
    switch (e.key) {
      case "ArrowDown":
        e.preventDefault();
        focusRow(rows[index + 1]);
        break;
      case "ArrowUp":
        e.preventDefault();
        focusRow(rows[index - 1]);
        break;
      case "Home":
        e.preventDefault();
        focusRow(rows[0]);
        break;
      case "End":
        e.preventDefault();
        focusRow(rows[rows.length - 1]);
        break;
      case "ArrowRight":
        e.preventDefault();
        if (!hasKids) break;
        if (!isOpen(node)) setOpen((o) => ({ ...o, [node.page.id]: true }));
        else focusRow(rows[index + 1]);
        break;
      case "ArrowLeft":
        e.preventDefault();
        if (hasKids && isOpen(node)) setOpen((o) => ({ ...o, [node.page.id]: false }));
        else focusRow(rows.find((r) => r.page.id === node.page.parent_id));
        break;
      case "Enter":
      case " ":
        e.preventDefault();
        router.push(pageHref(node.page.id));
        break;
    }
  };

  const onRowClick = (e: MouseEvent<HTMLDivElement>, node: TreeNode) => {
    if ((e.target as HTMLElement).closest("a,[data-chevron]")) return;
    router.push(pageHref(node.page.id));
  };

  return (
    <div role="tree" aria-label="Pages" className="flex flex-col">
      {rows.map((node, index) => {
        const { page } = node;
        const selected = page.id === selectedId;
        const hasKids = node.children.length > 0;
        const expanded = hasKids ? isOpen(node) : undefined;
        const kind = KIND_META[page.kind] ?? KIND_META.page;
        const Glyph = hasKids ? (expanded ? FolderOpen : Folder) : kind.glyph;
        return (
          <div
            key={page.id}
            role="treeitem"
            aria-level={node.depth + 1}
            aria-expanded={expanded}
            aria-selected={selected}
            tabIndex={page.id === tabbableId ? 0 : -1}
            ref={(el) => {
              if (el) rowRefs.current.set(page.id, el);
              else rowRefs.current.delete(page.id);
            }}
            onFocus={(e) => {
              if (e.target === e.currentTarget) setFocusId(page.id);
            }}
            onKeyDown={(e) => onKeyDown(e, node, index)}
            onClick={(e) => onRowClick(e, node)}
            className={cn(
              "flex min-h-9 cursor-pointer items-center gap-1 border-b border-rule pr-3 text-small text-foreground hover:bg-hover focus-visible:outline-offset-[-3px] pointer-coarse:min-h-11",
              selected && "bg-surface font-semibold selected-bar hover:bg-surface",
            )}
            style={{ paddingLeft: 6 + node.depth * 14 }}
          >
            <span
              data-chevron
              aria-hidden="true"
              className={cn("flex size-6 shrink-0 items-center justify-center text-muted-foreground", hasKids && "hover:text-foreground")}
              onClick={() => hasKids && setOpen((o) => ({ ...o, [page.id]: !isOpen(node) }))}
            >
              {hasKids ? <ChevronRight className={cn("size-4 transition-transform", expanded && "rotate-90")} /> : null}
            </span>
            <Glyph
              className="size-4 shrink-0"
              style={{ color: sectionInk(colors.get(page.id)) }}
              fill={hasKids ? "currentColor" : "none"}
              fillOpacity={0.25}
              aria-hidden="true"
            />
            <span className="sr-only">{kind.label}: </span>
            <Link title={page.title} href={pageHref(page.id)} tabIndex={-1} className="min-w-0 flex-1 truncate py-1.5">
              {page.title}
            </Link>
            <span className="tabular text-caption font-normal text-muted-foreground">
              {hasKids ? node.children.length : page.record_count}
              <span className="sr-only"> {hasKids ? "pages inside" : "records"}</span>
            </span>
          </div>
        );
      })}
    </div>
  );
}
