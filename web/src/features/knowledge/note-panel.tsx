"use client";

import { ArrowDownLeft, ArrowUpRight, List, Network } from "lucide-react";
import Link, { sampleHref, useRouter, useSample } from "@/lib/workspace";
import { useEffect, useId, useMemo, useRef, useState, type RefObject } from "react";
import { pageHref } from "./api";
import { sectionColors, sectionInk } from "./sections";
import type { Page, PageSummary } from "./types";
import { parseWikiLinks, resolveWikiTarget } from "./wiki-links";

type Reference = Pick<PageSummary, "id" | "title">;

const HEADINGS = ".kb-prose :is(h2,h3,h4,h5,h6)";

/** The body without its first heading when that heading only repeats the page title. */
export function noteBody(page: Pick<Page, "title" | "body_md">) {
  const heading = /^#[ \t]+([^\r\n]+)\r?\n?/.exec(page.body_md);
  return heading?.[1].trim() === page.title.trim() ? page.body_md.slice(heading[0].length).trimStart() : page.body_md;
}

/** Pages this body links to, each once. Links in code and to missing pages are left out. */
export function outgoingLinks(body: string, pages: readonly PageSummary[]) {
  const links = new Map<string, Reference>();
  for (const { target } of parseWikiLinks(body)) {
    const page = resolveWikiTarget(target, pages);
    if (page) links.set(page.id, page);
  }
  return [...links.values()];
}

/** The light on a dot of the local graph, to match the 3D scene. */
function GlassDot({ id, x, y, r }: { id: string; x: number; y: number; r: number }) {
  return (
    <g pointerEvents="none">
      <circle cx={x} cy={y} r={r} fill={`url(#${id}shade)`} />
      <circle cx={x} cy={y} r={r} fill={`url(#${id}light)`} />
    </g>
  );
}

const noPages: PageSummary[] = [];

export function NotePanel({ page, pages = noPages, reading, reader, onJump }: {
  page: Page;
  pages?: PageSummary[];
  reading: boolean;
  reader?: RefObject<HTMLElement | null>;
  onJump?: (target: HTMLElement) => void;
}) {
  const router = useRouter();
  const sample = useSample();
  const colors = useMemo(() => sectionColors(pages), [pages]);
  const ink = (id: string) => sectionInk(colors.get(id));
  const outgoing = useMemo(() => outgoingLinks(page.body_md, pages), [page.body_md, pages]);
  const neighbors = new Map([...page.backlinks, ...outgoing].map((p) => [p.id, p]));
  neighbors.delete(page.id);
  const dots = [...neighbors.values()].map((p, i) => {
    const angle = (i * Math.PI * 2) / neighbors.size - 0.7;
    const radius = i % 2 ? 0.73 : 1;
    // The notes lie on a tilted ring, so the lower ones are nearer.
    const near = Math.sin(angle) * radius;
    return { ...p, x: 105 + Math.cos(angle) * 83 * radius, y: 68 + near * 53, r: 7 + near * 1.8, near };
  });
  const glass = useId();
  const aside = useRef<HTMLElement>(null);
  const [headings, setHeadings] = useState<{ text: string; depth: number }[]>([]);
  // Read the rendered, sanitized Markdown so fences, heading aliases, and
  // setext headings have exactly the same meaning in the outline and note.
  useEffect(() => {
    const note = reader?.current ?? aside.current?.closest(".kb-note");
    if (!reading || !note) return;
    const frame = requestAnimationFrame(() => {
      setHeadings(
        [...note.querySelectorAll(HEADINGS)].map((el) => ({
          text: el.textContent ?? "",
          depth: Number(el.tagName[1]),
        })),
      );
    });
    return () => cancelAnimationFrame(frame);
  }, [page.body_md, reading, pages, reader]);
  const links = (items: Reference[], empty: string) =>
    items.length ? (
      items.map(({ id, title }) => (
        <Link key={id} href={pageHref(id)}>
          <i style={{ background: ink(id) }} />
          {title}
        </Link>
      ))
    ) : (
      <p>{empty}</p>
    );

  return (
    <aside ref={aside} className="kb-note-panel" aria-label="Note connections">
      {dots.length > 0 && (
        <section>
          <h2>
            <Network aria-hidden="true" />
            Local graph
          </h2>
          <svg className="kb-local" viewBox="0 0 210 136" role="group" aria-label="Directly linked notes">
            <defs>
              <radialGradient id={glass + "shade"} cx=".36" cy=".32" r=".74">
                <stop offset=".3" stopColor="var(--kb-glass-shade)" stopOpacity="0" />
                <stop offset="1" stopColor="var(--kb-glass-shade)" stopOpacity=".6" />
              </radialGradient>
              <radialGradient id={glass + "light"} cx=".33" cy=".27" r=".42">
                <stop offset="0" stopColor="var(--kb-glass-light)" stopOpacity=".95" />
                <stop offset="1" stopColor="var(--kb-glass-light)" stopOpacity="0" />
              </radialGradient>
            </defs>
            {dots.map((p) => (
              <line
                key={p.id}
                x1="105"
                y1="68"
                x2={p.x}
                y2={p.y}
                stroke={ink(p.id)}
                strokeOpacity={0.56 + p.near * 0.16}
                strokeWidth={1.3 + p.near * 0.5}
              />
            ))}
            {dots.map((p) => (
              <a
                key={p.id}
                href={sample ? sampleHref(pageHref(p.id)) : pageHref(p.id)}
                aria-label={p.title}
                onClick={(e) => {
                  if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
                  e.preventDefault();
                  router.push(pageHref(p.id));
                }}
              >
                <title>{p.title}</title>
                <circle cx={p.x} cy={p.y} r={p.r} fill={ink(p.id)} stroke="transparent" strokeWidth="8" />
                <GlassDot id={glass} x={p.x} y={p.y} r={p.r} />
              </a>
            ))}
            <circle cx="105" cy="68" r="11" fill={ink(page.id)} stroke="var(--background)" strokeWidth="2" />
            <GlassDot id={glass} x={105} y={68} r={11} />
          </svg>
        </section>
      )}
      {reading && headings.length > 0 && (
        <section>
          <h2>
            <List aria-hidden="true" />
            Outline
          </h2>
          {headings.map(({ depth, text }, i) => (
            <button
              key={i}
              type="button"
              style={{ paddingLeft: Math.max(0, depth - 3) * 10 }}
              onClick={(event) => {
                const note = reader?.current ?? event.currentTarget.closest(".kb-note");
                const target = note?.querySelectorAll<HTMLElement>(HEADINGS)[i];
                if (!target) return;
                target.scrollIntoView({ block: "start" });
                target.tabIndex = -1;
                if (onJump) onJump(target);
                else target.focus({ preventScroll: true });
              }}
            >
              {text}
            </button>
          ))}
        </section>
      )}
      <section>
        <h2>
          <ArrowDownLeft aria-hidden="true" />
          Backlinks <span>{page.backlinks.length}</span>
        </h2>
        {links(page.backlinks, `No page links here yet. Use [[${page.title}]] in another page.`)}
      </section>
      <section>
        <h2>
          <ArrowUpRight aria-hidden="true" />
          Outgoing links <span>{outgoing.length}</span>
        </h2>
        {links(outgoing, "This page links to no other page yet.")}
      </section>
    </aside>
  );
}
