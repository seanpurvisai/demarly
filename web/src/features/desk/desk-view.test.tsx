import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { SWRConfig } from "swr";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ToastProvider } from "@/components/ui/toast";

import { DeskView } from "./desk-view";
import type { Message } from "./types";

const nav = vi.hoisted(() => ({ query: "thread=one", replace: vi.fn() }));
vi.mock("next/navigation", () => ({
  usePathname: () => "/desk",
  useRouter: () => ({ replace: nav.replace, push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(nav.query),
}));

const at = "2026-01-01T10:00:00Z";
const agent = { id: "scout", name: "Scout", status: "ready", where: "cloud", product: "custom" };
const handoff = {
  id: "job", public_id: "hf-1", display_id: "HF-1", agent_id: "scout", agent_name: "Scout", state: "done", open: false,
  title: "Pick a topic", brief: "Pick a topic", created_at: at, finished_at: at, last_event_seq: 1, state_version: 1,
};
const message = (seq: number, part: Partial<Message>): Message => ({
  id: `m${seq}`, thread_id: "one", seq, kind: "user", author_type: "user", author_id: null, body: "", data: {}, created_at: at, ...part,
});
const conversation = (demo: boolean) => [
  message(1, { body: "What next?", data: demo ? { demo_replay: true } : {} }),
  message(2, { kind: "handoff", author_type: "orchestrator", data: { handoff_id: "job", handoff: handoff as never } }),
  message(3, {
    kind: "result", author_type: "agent", author_id: "scout", body: "Publish the interview.",
    data: { handoff_id: "job", handoff: handoff as never, summary: "Interview", pages: [{ id: "p1", title: "Interview notes" }] },
  }),
];

function show(messages: Message[]) {
  const thread = { id: "one", title: "Topics", archived_at: null, last_message_at: at, created_at: at, open_handoffs: 0, waiting_on_you: 0 };
  const fetcher = async (path: string) => {
    if (path.startsWith("/desk/threads?")) return [thread];
    if (path.startsWith("/desk/threads/one/messages")) return messages;
    if (path === "/desk/threads/one") return thread;
    if (path === "/needs-you") return { items: [], counts: { approval: 0, question: 0, failure: 0, total: 0 }, visible: 0, hidden: 0 };
    if (path.startsWith("/agents")) return [agent];
    throw new Error(`Unexpected read: ${path}`);
  };
  return render(
    <SWRConfig value={{ fetcher, provider: () => new Map() }}>
      <ToastProvider><DeskView /></ToastProvider>
    </SWRConfig>,
  );
}

const button = (name: string | RegExp) => screen.getByRole("button", { name });
const kinds = () => [...screen.getByRole("log").querySelectorAll("article")].map((el) => el.dataset.kind);

beforeEach(() => {
  nav.query = "thread=one";
  nav.replace.mockClear();
  vi.stubGlobal("matchMedia", () => ({ matches: true, addEventListener: () => {}, removeEventListener: () => {} }));
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("the Desk", () => {
  it("keeps the regular transcript for signed-in threads", async () => {
    show(conversation(false));
    await screen.findByText("Publish the interview.");
    expect(kinds()).toEqual(["user", "handoff", "result"]);
    expect(screen.queryByRole("button", { name: "Replay replies" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Interview notes" })).toBeNull();
    expect(button("Ask another agent")).toBeTruthy();
  });

  it("shows a prepared thread as a group chat and replays it without sending", async () => {
    const fetch = vi.fn();
    vi.stubGlobal("fetch", fetch);
    show(conversation(true));
    await screen.findByText("Publish the interview.");
    expect(kinds()).toEqual(["user", "result"]);
    expect(screen.getByRole("link", { name: "Interview notes" }).getAttribute("href")).toBe("/knowledge/p1");
    expect(button("Ask another agent")).toBeTruthy();

    vi.useFakeTimers();
    fireEvent.click(button("Replay replies"));
    expect(kinds()).toEqual(["user"]);
    act(() => void vi.advanceTimersByTime(1100));
    expect(kinds()).toEqual(["user", "result"]);
    expect(button("Replay replies")).toBeTruthy();

    fireEvent.click(button("Replay replies"));
    fireEvent.click(button("Show all replies"));
    expect(kinds()).toEqual(["user", "result"]);
    expect(fetch).not.toHaveBeenCalled();
  });

  it("keeps the draft through full screen, which starts without the threads rail", async () => {
    show(conversation(false));
    const box = (await screen.findByRole("textbox")) as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: "Half a thought" } });
    expect(button("Threads").getAttribute("aria-expanded")).toBe("true");

    fireEvent.click(button("Full screen group chat"));
    expect(button("Threads").getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByRole("navigation", { name: "Threads" })).toBeNull();
    expect(screen.getByRole("textbox")).toBe(box);

    fireEvent.keyDown(box, { key: "Escape" });
    expect(button("Full screen group chat")).toBeTruthy();
    expect(button("Threads").getAttribute("aria-expanded")).toBe("true");
    expect(box.value).toBe("Half a thought");
  });

  it("opens and closes Needs you through the address, keeping the rest of it", async () => {
    const view = show(conversation(false));
    await screen.findByRole("textbox");
    expect(screen.queryByRole("complementary", { name: "Needs you" })).toBeNull();
    fireEvent.click(button("Needs you"));
    expect(nav.replace).toHaveBeenLastCalledWith("/desk?thread=one&needs=1", { scroll: false });
    view.unmount();

    nav.query = "thread=one&needs=1";
    show(conversation(false));
    await waitFor(() => expect(screen.getByRole("complementary", { name: "Needs you" })).toBeTruthy());
    await screen.findByRole("textbox");
    fireEvent.click(button("Needs you"));
    expect(nav.replace).toHaveBeenLastCalledWith("/desk?thread=one", { scroll: false });
  });
});
