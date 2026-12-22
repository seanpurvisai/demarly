import { deskPaths, type deskApi } from "@/features/desk/api";
import type { Message, NeedsYou, Thread } from "@/features/desk/types";
import { ApiError } from "@/lib/api";

import { agents } from "./team";

const pages = {
  "discovery-call": "Northside Studio — Discovery Call",
  script: "Copy-Paste Guy — Reel Script",
  outliers: "Top Performing Reels",
  outreach: "Outreach Playbook",
  launch: "Production Checklist",
};

type Line = [author: string, body: string, ...notes: (keyof typeof pages)[]];
type Conversation = [id: string, title: string, lines: Line[]];

const conversations: Conversation[] = [
  ["studio", "From sales call to reel", [
    ["you", "Pull the strongest objection from the Northside call. How would you turn it into a short video?"],
    ["hermes", "The clearest line was **“I copy notes between tabs all day.”** They already have the tools. They want the next person to start with the same context.", "discovery-call"],
    ["muse", "Open with the frustration, then show the handoff. Our strongest examples start with one familiar task people can see.", "outliers"],
    ["dot", "I’d start here.\n\n**I hired a team of AI agents and somehow became their copy-paste guy.**\n\nThen show this call turning into a script without pasting the notes again.", "script"],
    ["claude", "Keep the quote on screen as the first shot. Cut to the shared note, then the draft. End with all three agents in the same conversation.", "launch"],
  ]],
  ["research", "What made the best reels work?", [
    ["you", "Compare the opening shots. Which one should we try next?"],
    ["outliers", "The clearest stories show the repeated task first. A wall of apps takes longer to explain.", "outliers"],
    ["trends", "People keep asking what the next agent can actually see. Let the viewer follow a sentence through the workflow."],
    ["muse", "Use the Northside quote, then highlight it in the brief. Hold the wide shot of the team until the end.", "discovery-call"],
  ]],
  ["sales", "Northside follow-up", [
    ["you", "Prepare a reply for Northside and leave it here for review."],
    ["grok", "They asked how shared notes work. Use their own example instead of a list of features.", "discovery-call"],
    ["email", "Draft — Thanks for the walkthrough. Could we show you how your call notes become a brief and a first draft in one workspace?", "outreach"],
    ["replies", "I’d keep that question as the only next step. Nothing has been sent."],
  ]],
  ["production", "Thursday recording plan", [
    ["you", "What should we capture before Thursday’s edit?"],
    ["calendar", "Start with the call transcript and the script side by side. Leave a separate slot for the map."],
    ["captions", "Keep “copy-paste guy” together on one line, then underline the quote in the call notes.", "script"],
    ["cut", "The screen list is ready. Capture the group chat in full screen and show the links back to the original note.", "launch"],
  ]],
];

const clear: NeedsYou = {
  items: [], counts: { approval: 0, question: 0, failure: 0, total: 0 }, visible: 0, hidden: 0,
};

/** Each visit gets a fresh transcript. New messages stay here and never dispatch an agent. */
export function createSampleDesk(now = Date.now()) {
  const threads = new Map<string, Thread>();
  const messages = new Map<string, Message[]>();
  function get(id: string) {
    const thread = threads.get(id);
    if (!thread) throw new ApiError(404, "sample_thread", "This thread is not in the sample team.");
    return thread;
  }
  function create(id: string, title: string, at: string) {
    const thread: Thread = {
      id, title, created_at: at, updated_at: at, last_message_at: null, archived_at: null, created_by: null,
      last_message_seq: 0, preview: null, open_handoffs: 0, waiting_on_you: 0,
    };
    threads.set(id, thread);
    messages.set(id, []);
    return thread;
  }
  function append(id: string, [author, body, ...notes]: Line, at: string) {
    const thread = get(id);
    const seq = thread.last_message_seq + 1;
    const user = author === "you";
    const message: Message = {
      id: `${id}-${seq}`, thread_id: id, seq, created_at: at, kind: user ? "user" : "result",
      author_type: user ? "user" : "agent", author_id: user ? null : author, body,
      data: user ? (seq === 1 && conversations.some(([key]) => key === id) ? { demo_replay: true } : {}) :
        { outcome: "done", pages: notes.map((key) => ({ id: key, title: pages[key] })) },
    };
    messages.get(id)!.push(message);
    threads.set(id, {
      ...thread, title: thread.title || body.slice(0, 64), preview: body.slice(0, 110),
      last_message_seq: seq, updated_at: at, last_message_at: at,
    });
    return message;
  }
  conversations.forEach(([id, title, lines], i) => {
    const time = (step: number) => new Date(now - ((i * 165 + 10) - step) * 60_000).toISOString();
    create(id, title, time(0));
    lines.forEach((line, step) => append(id, line, time(step)));
  });
  const api: typeof deskApi = {
    threads: async (archived = "false") => Array.from(threads.values())
      .filter((t) => archived === "all" || !!t.archived_at === (archived === "true"))
      .sort((a, b) => b.updated_at.localeCompare(a.updated_at)),
    createThread: async (title = "") => create(`local-${threads.size}`, title, new Date().toISOString()),
    updateThread: async (id, { title, archived }) => {
      const thread = get(id);
      const next = {
        ...thread, title: title ?? thread.title,
        archived_at: archived === undefined ? thread.archived_at : archived ? new Date().toISOString() : null,
      };
      threads.set(id, next);
      return next;
    },
    messages: async (id, after = 0) => (messages.get(get(id).id) ?? []).filter((m) => m.seq > after),
    post: async (id, body) => append(id, ["you", body], new Date().toISOString()),
    review: async () => { throw new ApiError(403, "sample_review", "Reviews require a connected agent."); },
    needsYou: async () => clear,
  };
  const read = async (path: string) => {
    if (path === "/agents") return agents;
    if (path === deskPaths.needsYou) return clear;
    for (const filter of ["false", "true", "all"] as const) {
      if (path === deskPaths.threads(filter)) return api.threads(filter);
    }
    for (const id of threads.keys()) {
      if (path === deskPaths.thread(id)) return get(id);
      if (path === deskPaths.messages(id)) return api.messages(id);
    }
    throw new ApiError(404, "sample_missing", "This item is not part of the sample workspace.");
  };
  return { api, read };
}
