import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { SWRConfig } from "swr";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ToastProvider } from "@/components/ui/toast";

import { KB_PATHS } from "./api";
import { EditTab } from "./edit-tab";
import { layoutSimulation, seedLayout, type GraphNode } from "./graph-model";
import { Markdown } from "./markdown";
import { NotePanel, noteBody, outgoingLinks } from "./note-panel";
import { INKS, sectionColors, sectionInk } from "./sections";
import { KnowledgeShell } from "./shell";
import type { Page, PageSummary } from "./types";

const nav = vi.hoisted(() => ({ pathname: "/knowledge", push: vi.fn() }));
vi.mock("next/navigation", () => ({
  usePathname: () => nav.pathname,
  useRouter: () => ({ push: nav.push, replace: vi.fn() }),
}));
vi.mock("./live", async (original) => ({ ...(await original<typeof import("./live")>()), useKnowledgeLive: vi.fn() }));

function summary(slug: string, parent_id: string | null = null): PageSummary {
  return {
    slug,
    title: slug,
    id: slug,
    parent_id,
    kind: "page",
    position: 0,
    record_count: 0,
    updated_at: "2026-01-01T00:00:00Z",
    updated_by: { type: "user", label: "Owner" },
  };
}

const note = (slug: string, body_md = "", backlinks: Page["backlinks"] = []) =>
  ({ ...summary(slug), body_md, content_hash: `hash-${slug}`, source_id: null, backlinks }) as Page;

describe("section inks", () => {
  it("gives descendants their section's ink in any order, including after a move", () => {
    const child = summary("note", "folder");
    const pages = [child, summary("customers"), summary("product"), summary("folder", "product")];
    const colors = sectionColors(pages);
    expect(colors.get("note")).toBe(colors.get("product"));
    expect(colors.get("customers")).not.toBe(colors.get("note"));
    child.parent_id = "customers";
    expect(sectionColors(pages).get("note")).toBe(colors.get("customers"));
  });

  it("handles missing parents, cycles and unknown section names", () => {
    const pages = [summary("a", "b"), summary("b", "a"), summary("c", "missing"), summary("constructor")];
    const colors = sectionColors(pages);
    expect(colors.size).toBe(4);
    for (const ink of colors.values()) expect(INKS).toContain(ink);
    expect(sectionInk()).toBe("var(--kb-ink-index)");
  });

  it("keeps the notes of one section together on the graph", () => {
    const nodes: GraphNode[] = ["product", "customers"].flatMap((root) =>
      [summary(root), ...["1", "2", "3"].map((n) => summary(root + n, root))].map((p) => ({ ...p, degree: 1 })),
    );
    const placed = seedLayout(nodes);
    layoutSimulation(placed, []).tick(78);
    const center = (ink: string) => {
      const group = placed.filter((n) => n.ink === ink);
      return { x: group.reduce((s, n) => s + n.x, 0) / group.length, y: group.reduce((s, n) => s + n.y, 0) / group.length };
    };
    const [a, b] = [center("blue"), center("jade")];
    for (const n of placed) {
      const [own, other] = n.ink === "blue" ? [a, b] : [b, a];
      expect(Math.hypot(n.x - own.x, n.y - own.y)).toBeLessThan(Math.hypot(n.x - other.x, n.y - other.y));
    }
  });
});

describe("notes", () => {
  it("drops only a first heading that repeats the title", () => {
    expect(noteBody({ title: "Pricing", body_md: "# Pricing\r\n\r\n## Plans" })).toBe("## Plans");
    expect(noteBody({ title: "Pricing", body_md: "# Plans" })).toBe("# Plans");
    expect(noteBody({ title: "Pricing", body_md: "## Pricing" })).toBe("## Pricing");
  });

  it("lists each outgoing link once and ignores code and missing pages", () => {
    const pages = [summary("pricing"), summary("sales")];
    const links = outgoingLinks("[[Pricing]] [[pricing|Plans]] [[missing]] `[[sales]]`", pages);
    expect(links.map((link) => link.id)).toEqual(["pricing"]);
  });
});

describe("workspace", () => {
  const pages = [summary("product"), summary("roadmap", "product"), summary("customers")];

  beforeEach(() => {
    nav.pathname = "/knowledge";
    nav.push.mockClear();
    Element.prototype.scrollIntoView = vi.fn();
    vi.stubGlobal("fetch", vi.fn(() => new Promise(() => undefined)));
  });
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  const fallback = { [KB_PATHS.tree]: pages, [KB_PATHS.sources]: [], [KB_PATHS.proposals("pending")]: [] };
  const app = (children: ReactNode) => (
    <SWRConfig value={{ provider: () => new Map(), fallback }}>
      <ToastProvider>
        <KnowledgeShell>{children}</KnowledgeShell>
      </ToastProvider>
    </SWRConfig>
  );
  const strip = () => within(screen.getByRole("navigation", { name: "Open knowledge tabs" }));

  it("keeps an unsaved draft across tabs and asks before discarding it", async () => {
    nav.pathname = "/knowledge/roadmap";
    const editor = <EditTab page={note("roadmap", "First")} />;
    const { rerender } = render(app(editor));
    fireEvent.change(screen.getByLabelText("Page markdown"), { target: { value: "Second" } });

    nav.pathname = "/knowledge/customers";
    rerender(app(<p>Customers</p>));
    expect(strip().getByRole("link", { name: /customers/ }).getAttribute("aria-current")).toBe("page");
    expect(strip().getByRole("link", { name: /roadmap/ }).getAttribute("href")).toBe("/knowledge/roadmap?tab=edit");

    nav.pathname = "/knowledge/roadmap";
    rerender(app(editor));
    expect((screen.getByLabelText("Page markdown") as HTMLTextAreaElement).value).toBe("Second");

    fireEvent.click(strip().getByRole("button", { name: "Close roadmap" }));
    expect(nav.push).not.toHaveBeenCalled();
    fireEvent.click(await screen.findByRole("button", { name: "Discard changes" }));
    // The page behind a dialog is hidden until the dialog has closed.
    await waitFor(() => expect(strip().queryByRole("link", { name: /roadmap/ })).toBeNull());
    expect(nav.push).toHaveBeenCalledWith("/knowledge/customers");
  });

  it.each([false, true])("reveals the upload queue after a window drop (narrow = %s)", (narrow) => {
    vi.stubGlobal("matchMedia", () => ({ matches: narrow, addEventListener: vi.fn(), removeEventListener: vi.fn() }));
    render(app(<p>Graph</p>));
    const toggle = screen.getByRole("button", { name: "File explorer" });
    if (!narrow) fireEvent.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    fireEvent.drop(window, { dataTransfer: { types: ["Files"], files: [] } });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    fireEvent.drop(window, { dataTransfer: { types: ["Files"], files: [new File(["Test"], "Brief.txt")] } });
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByText("Brief.txt")).toBeTruthy();
  });

  it("opens the explorer as a drawer on narrow screens, and returns focus on Escape", () => {
    vi.stubGlobal("matchMedia", () => ({ matches: true, addEventListener: vi.fn(), removeEventListener: vi.fn() }));
    render(app(<p>Graph</p>));
    const toggle = screen.getByRole("button", { name: "File explorer" });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(toggle);
    const close = screen.getByRole("button", { name: "Close explorer" });
    expect(document.activeElement).toBe(close);
    fireEvent.keyDown(close, { key: "Escape" });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(document.activeElement).toBe(toggle);
  });

  it("shows a note's connections, and colours wiki links by section", () => {
    const page = note("roadmap", "See [[customers]].", [{ id: "product", title: "product" }]);
    render(
      <>
        <Markdown source={page.body_md} pages={pages} />
        <NotePanel page={page} pages={pages} reading={false} />
      </>,
    );
    const panel = within(screen.getByRole("complementary", { name: "Note connections" }));
    // Once in the local graph and once in its list.
    expect(panel.getAllByRole("link", { name: "product" })).toHaveLength(2);
    expect(panel.getAllByRole("link", { name: "customers" })).toHaveLength(2);
    const inline = document.querySelector<HTMLElement>(".kb-wikilink");
    expect(inline?.getAttribute("href")).toBe("/knowledge/customers");
    expect(inline?.getAttribute("style")).toContain("--kb-ink-jade");
  });
});
