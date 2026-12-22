import type { Entry } from "./types";

/**
 * A prepared demo thread opens with a user message carrying `data.demo_replay: true`. Only fixtures
 * set it: the API never does, so signed-in threads keep the regular transcript.
 *
 * In a prepared thread a completed job reads as the agent's reply, so its ticket is dropped. Open
 * jobs, questions, failures and approvals stay. Returns null for every other thread.
 */
export function preparedConversation(entries: Entry[]): Entry[] | null {
  if (entries[0]?.kind !== "user" || entries[0].data.demo_replay !== true) return null;
  const answered = new Set(entries.filter(isPreparedReply).map((e) => e.data.handoff_id).filter(Boolean));
  return entries.filter((e) => e.kind !== "handoff" || !answered.has(e.data.handoff_id));
}

export function isPreparedReply(entry: Entry): boolean {
  return entry.kind === "result" && entry.author_type === "agent" && (!entry.data.outcome || entry.data.outcome === "done");
}

/** How long the newest revealed entry stays alone: a prompt briefly, a reply long enough to read. */
export function replayDelay(entry: Entry | undefined): number {
  return entry?.kind === "user" ? 1100 : 4500;
}

/** Knowledge pages from `data.pages`. Ids that could leave /knowledge are dropped. */
export function linkedPages(raw: unknown): { id: string; title: string }[] {
  if (!Array.isArray(raw)) return [];
  return raw.filter(
    (page): page is { id: string; title: string } =>
      !!page && typeof page.id === "string" && /^[A-Za-z0-9_-]+$/.test(page.id) && typeof page.title === "string" && !!page.title.trim(),
  );
}
