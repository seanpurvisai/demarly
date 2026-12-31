// The transcript's state, as pure functions: dedupe by id, order by `seq`, and swap an optimistic
// entry for the stored message. The hook feeds them; the tests pin the rules.
import type { Handoff } from "@/features/handoffs/types";

import type { Entry, Message } from "./types";

export interface TranscriptState {
  entries: Entry[];
  /** Live handoffs by id: what `handoff` events say, newer than the snapshot inside a message. */
  handoffs: Record<string, Handoff>;
}

export const emptyTranscript: TranscriptState = { entries: [], handoffs: {} };

export type TranscriptAction =
  | { type: "load"; messages: Message[] }
  | { type: "message"; message: Message }
  | { type: "handoff"; handoff: Handoff }
  | { type: "choice"; messageId: string; data: Record<string, unknown> }
  | { type: "optimistic"; entry: Entry }
  | { type: "confirm"; localId: string; message: Message }
  | { type: "fail"; localId: string; error: string }
  | { type: "retry"; localId: string }
  | { type: "discard"; localId: string };

export const isLocal = (e: Pick<Entry, "id">): boolean => e.id.startsWith("local:");

/** Stored entries by seq, then this browser's unconfirmed ones in the order they were typed. */
export function sortEntries(entries: Entry[]): Entry[] {
  const stored = entries.filter((e) => e.seq != null).sort((a, b) => (a.seq as number) - (b.seq as number));
  const local = entries.filter((e) => e.seq == null);
  return [...stored, ...local];
}

/** Insert or replace stored messages. Replaces by id, so a fresher snapshot wins. */
export function mergeMessages(entries: Entry[], incoming: Message[]): Entry[] {
  const byId = new Map(entries.map((e) => [e.id, e]));
  for (const m of incoming) byId.set(m.id, { ...m });
  return sortEntries([...byId.values()]);
}

/**
 * A stored user message arrived (over the stream or a POST answer). If this browser has an
 * unconfirmed entry with the same text, that entry was the optimistic copy of it: drop it.
 */
function dropMatchingLocal(entries: Entry[], message: Message): Entry[] {
  if (message.kind !== "user" || message.data.review || entries.some((e) => e.id === message.id)) return entries;
  const index = entries.findIndex((e) => isLocal(e) && !e.failed && e.body === message.body);
  if (index < 0) return entries;
  return entries.filter((_, i) => i !== index);
}

function newerHandoff(current: Handoff | undefined, incoming: Handoff): boolean {
  if (!current) return true;
  if (incoming.last_event_seq !== current.last_event_seq) return incoming.last_event_seq > current.last_event_seq;
  return incoming.state_version >= current.state_version;
}

export function transcriptReducer(state: TranscriptState, action: TranscriptAction): TranscriptState {
  switch (action.type) {
    case "load": {
      const entries = state.entries;
      const handoffs = { ...state.handoffs };
      for (const m of action.messages) {
        const h = m.data?.handoff;
        if (h && newerHandoff(handoffs[h.id], h)) handoffs[h.id] = h;
      }
      return { entries: mergeMessages(entries, action.messages), handoffs };
    }
    case "message": {
      const h = action.message.data?.handoff;
      const handoffs = h && newerHandoff(state.handoffs[h.id], h) ? { ...state.handoffs, [h.id]: h } : state.handoffs;
      return { entries: mergeMessages(dropMatchingLocal(state.entries, action.message), [action.message]), handoffs };
    }
    case "handoff":
      return newerHandoff(state.handoffs[action.handoff.id], action.handoff)
        ? { ...state, handoffs: { ...state.handoffs, [action.handoff.id]: action.handoff } }
        : state;
    case "choice":
      return {
        ...state,
        entries: state.entries.map((e) => (e.id === action.messageId ? { ...e, data: { ...e.data, ...action.data } } : e)),
      };
    case "optimistic":
      return { ...state, entries: sortEntries([...state.entries.filter((e) => e.id !== action.entry.id), action.entry]) };
    case "confirm": {
      const without = state.entries.filter((e) => e.id !== action.localId);
      return { ...state, entries: mergeMessages(without, [action.message]) };
    }
    case "fail":
      return {
        ...state,
        entries: state.entries.map((e) => (e.id === action.localId ? { ...e, pending: false, failed: action.error } : e)),
      };
    case "retry":
      return {
        ...state,
        entries: state.entries.map((e) => (e.id === action.localId ? { ...e, pending: true, failed: undefined } : e)),
      };
    case "discard":
      return { ...state, entries: state.entries.filter((e) => e.id !== action.localId) };
  }
}

export function lastSeq(entries: readonly Entry[]): number {
  return entries.reduce((n, e) => (e.seq != null && e.seq > n ? e.seq : n), 0);
}

/** The handoff a message is about: the live copy when there is one, else the snapshot it carried. */
export function handoffFor(entry: Entry, live: Record<string, Handoff>): Handoff | null {
  const id = entry.data?.handoff_id;
  if (id && live[id]) return live[id];
  return entry.data?.handoff ?? null;
}

/** Handoffs of this thread that are still open, newest first. */
export function openHandoffs(live: Record<string, Handoff>): Handoff[] {
  return Object.values(live)
    .filter((h) => h.open)
    .sort((a, b) => b.created_at.localeCompare(a.created_at));
}

/**
 * The open handoffs a plain message would reach, in preference order: agents waiting for an
 * answer (oldest question first), else the other open handoffs (newest first). More than one
 * candidate means the router asks the sender which agent should receive the reply.
 */
export function replyCandidates(live: Record<string, Handoff>): Handoff[] {
  const open = openHandoffs(live).filter((h) => h.state !== "stop_requested");
  const asking = open
    .filter((h) => h.state === "needs_input")
    .sort((a, b) => (a.question?.asked_at ?? "").localeCompare(b.question?.asked_at ?? ""));
  return asking.length ? asking : open;
}

/**
 * The open handoff the next plain message reaches, or null when there is none or when several
 * open handoffs are plausible and the sender has to pick one.
 */
export function replyTarget(live: Record<string, Handoff>): Handoff | null {
  const candidates = replyCandidates(live);
  return candidates.length === 1 ? candidates[0] : null;
}

let counter = 0;
export function localId(): string {
  counter += 1;
  return `local:${Date.now().toString(36)}-${counter}`;
}

export function optimisticEntry(threadId: string, body: string, id = localId(), now = new Date()): Entry {
  return {
    id,
    thread_id: threadId,
    seq: null,
    kind: "user",
    author_type: "user",
    author_id: null,
    body,
    data: {},
    created_at: now.toISOString(),
    pending: true,
  };
}
