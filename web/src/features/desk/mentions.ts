// @mentions in the composer: find the one being typed, filter the picker, insert the pick, and
// work out who a finished message is addressed to. Pure, so it is tested without a browser.
import type { Agent } from "@/features/agents/types";

export interface MentionQuery {
  /** Index of the `@` in the text. */
  start: number;
  /** What follows the `@`, up to the caret. */
  query: string;
}

/** The handle written after `@`: spaces become hyphens, which every router variant understands. */
export function mentionHandle(name: string): string {
  return name.trim().replace(/\s+/g, "-");
}

/** The `@query` the caret is inside, or null. An `@` must start the text or follow whitespace. */
export function findMentionQuery(text: string, caret: number): MentionQuery | null {
  const before = text.slice(0, Math.max(0, Math.min(caret, text.length)));
  const match = /(^|\s)@([^\s@]*)$/.exec(before);
  if (!match) return null;
  return { start: before.length - match[2].length - 1, query: match[2] };
}

const slug = (s: string) => s.trim().toLowerCase().replace(/[\s_]+/g, "-");

export function hasBroadcastMention(text: string): boolean {
  return /(?<![\p{L}\p{N}_@./+%\-])@(?:all|everyone)(?![\p{L}\p{N}_@]|-\w|\.\w)/iu.test(text);
}

/** Agents that match what was typed, best first. The orchestrator is not a target. */
export function filterAgents(agents: readonly Agent[], query: string, limit = 8): Agent[] {
  const q = slug(query);
  const pool = agents.filter((a) => !a.is_orchestrator);
  if (!q) return pool.slice(0, limit);
  const scored: [number, Agent][] = [];
  for (const a of pool) {
    const name = slug(a.name);
    const hay = `${name} ${slug(a.title ?? "")}`;
    let score = -1;
    if (name === q) score = 0;
    else if (name.startsWith(q)) score = 1;
    else if (name.split("-").some((w) => w.startsWith(q))) score = 2;
    else if (hay.includes(q)) score = 3;
    if (score >= 0) scored.push([score, a]);
  }
  return scored.sort((a, b) => a[0] - b[0] || a[1].name.localeCompare(b[1].name)).slice(0, limit).map(([, a]) => a);
}

/** Replace the `@query` with `@Handle ` and say where the caret goes. */
export function insertMention(text: string, mention: MentionQuery, agentName: string): { text: string; caret: number } {
  const end = mention.start + 1 + mention.query.length;
  const insert = `@${mentionHandle(agentName)} `;
  const rest = text.slice(end).replace(/^[ \t]/, "");
  const next = text.slice(0, mention.start) + insert + rest;
  return { text: next, caret: mention.start + insert.length };
}

/**
 * Who a message starting with `@name` is addressed to. Mirrors the API's rules: the longest agent
 * name that matches wins, spaces may be written as hyphens, underscores or not at all, and
 * `@Hermes2` is not `@Hermes`.
 */
export function leadingMention(text: string, agents: readonly Agent[]): Agent | null {
  const body = text.trimStart();
  if (!body.startsWith("@")) return null;
  const after = body.slice(1).toLowerCase();
  let best: { agent: Agent; length: number } | null = null;
  for (const agent of agents) {
    const name = agent.name.trim();
    if (!name || agent.is_orchestrator) continue;
    const variants = new Set([name, name.replace(/ /g, "-"), name.replace(/ /g, "_"), name.replace(/ /g, "")]);
    for (const variant of variants) {
      const v = variant.toLowerCase();
      if (!after.startsWith(v)) continue;
      const tail = after.slice(v.length);
      if (tail && (/[a-z0-9]/i.test(tail[0]) || tail[0] === "_" || tail[0] === "-")) continue;
      if (!best || v.length > best.length) best = { agent, length: v.length };
    }
  }
  return best?.agent ?? null;
}

/** Each shortcut must address one available agent unambiguously. */
export function suggestedAgents(agents: Agent[]) {
  const names = new Map<string, Agent | null>();
  for (const agent of agents) {
    if (agent.is_orchestrator) continue;
    const key = slug(agent.name);
    names.set(key, names.has(key) ? null : agent);
  }
  return [...names.values()].filter((a): a is Agent =>
    !!a && a.status === "ready" && !a.paused_at && !a.name.includes("@") &&
    !hasBroadcastMention("@" + mentionHandle(a.name)),
  ).slice(0, 6);
}
