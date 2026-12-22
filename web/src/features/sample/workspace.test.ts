import { describe, expect, it, vi } from "vitest";

import { departmentLayout } from "@/features/agents/map-model";
import { deskPaths } from "@/features/desk/api";
import type { Message } from "@/features/desk/types";
import { sampleHref } from "@/lib/workspace";

import { createSampleDesk } from "./desk";
import { createSampleKnowledge } from "./knowledge";
import { agents, departments, productTeam } from "./team";

describe("preview navigation", () => {
  it("keeps deep links and browser navigation inside the demo", () => {
    expect(sampleHref("/desk?thread=one&needs=1")).toBe("/dev/desk?thread=one&needs=1");
    expect(sampleHref("/knowledge/call?tab=edit#intro")).toBe("/dev/knowledge/call?tab=edit#intro");
    expect(sampleHref("/agents/hermes")).toBe("/dev/map?agent=hermes");
    expect(sampleHref("/connectors?tab=access")).toBe("/dev/connectors?tab=access");
    for (const href of ["/dev/map", "/desktop", "/knowledgebase", "/agent", "#topic", "https://example.com"]) {
      expect(sampleHref(href)).toBe(href);
    }
  });

  it("resolves every prepared reply and note against the shared studio", async () => {
    const desk = createSampleDesk();
    const notes = createSampleKnowledge();
    const roster = new Set(agents.map((a) => a.id));
    for (const thread of await desk.api.threads()) {
      const messages = await desk.read(deskPaths.messages(thread.id)) as Message[];
      expect(messages[0].data.demo_replay).toBe(true);
      for (const message of messages.slice(1)) {
        expect(roster.has(message.author_id!)).toBe(true);
        for (const note of message.data.pages as { id: string; title: string }[]) {
          expect((await notes.api.getPage(note.id)).title).toBe(note.title);
        }
      }
    }
  });

  it("keeps local replies, archive state and newly created threads out of other previews", async () => {
    const fetch = vi.spyOn(globalThis, "fetch");
    try {
      const { api, read } = createSampleDesk();
      const second = createSampleDesk();
      const t = await api.createThread();
      await api.post(t.id, "Test message");
      await api.updateThread(t.id, { archived: true, title: "Local thread" });
      expect((await api.threads("true"))[0].title).toBe("Local thread");
      expect((await api.messages(t.id))[0].body).toBe("Test message");
      expect(await second.api.threads("true")).toEqual([]);
      await expect(second.read(deskPaths.thread(t.id))).rejects.toMatchObject({ status: 404 });
      await expect(read("/me")).rejects.toMatchObject({ status: 404 });
      expect(fetch).not.toHaveBeenCalled();
    } finally {
      fetch.mockRestore();
    }
  });
});

describe("studio departments", () => {
  for (const folded of [false, true]) {
    it(`keeps reporting lines and non-overlapping cards in ${folded ? "two" : "five"} columns`, () => {
      const { sizes, positions, edges } = departmentLayout(agents, departments, folded)!;
      expect(sizes.size).toBe(17);
      expect(edges).toHaveLength(16);
      expect(new Set(Array.from(departments.keys(), (id) => positions[id].x)).size).toBe(folded ? 2 : 5);
      for (const a of agents) {
        const p = positions[a.id];
        const size = sizes.get(a.id)!;
        if (a.reports_to) {
          const parent = positions[a.reports_to];
          const bottom = parent.y + sizes.get(a.reports_to)!.height;
          const edge = edges.find((e) => e.target === a.id)!;
          expect(edge.source).toBe(a.reports_to);
          expect(p.y - edge.drop).toBeGreaterThan(bottom);
        }
        for (const b of agents) {
          if (a === b) continue;
          const q = positions[b.id];
          const other = sizes.get(b.id)!;
          expect(p.x + size.width <= q.x || q.x + other.width <= p.x ||
            p.y + size.height <= q.y || q.y + other.height <= p.y).toBe(true);
        }
      }
    });
  }

  it("falls back to the general tree for a different or deeper team", () => {
    expect(departmentLayout(productTeam, departments)).toBeNull();
    const deeper = agents.map((a) => a.id === "email" ? { ...a, reports_to: "outreach" } : a);
    expect(departmentLayout(deeper, departments)).toBeNull();
  });
});
