"use client";
// SWR hooks and live updates for the Desk.
import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import { mutate as globalMutate, useSWRConfig } from "swr";
import { useSample } from "@/lib/workspace";

import { refreshHandoffs, useTenantEvents } from "@/features/handoffs/hooks";
import type { Handoff } from "@/features/handoffs/types";
import { useEventStream, type StreamEvent } from "@/lib/sse";
import { useApi } from "@/lib/swr";
import { useMedia } from "@/lib/use-media";

import { deskApi as liveDesk, deskPaths } from "./api";
import { emptyTranscript, lastSeq, optimisticEntry, transcriptReducer } from "./messages";
import type { Message, NeedsYou, OrchestratorSettings, ReviewRequest, Thread } from "./types";

export function useThreads(archived: "false" | "true" | "all" = "false") {
  return useApi<Thread[]>(deskPaths.threads(archived));
}

export function useNeedsYouList() {
  return useApi<NeedsYou>(deskPaths.needsYou);
}

export function useOrchestratorSettings() {
  return useApi<OrchestratorSettings>(deskPaths.orchestratorSettings, { revalidateOnFocus: false });
}

// The thread list and single threads; not the message reads, which the live stream keeps current.
const THREAD_KEY = /^\/desk\/threads(\?|\/[^/?]+$)/;

/** Revalidate everything the Desk shows: thread lists, Needs you, approvals and handoffs. */
export function refreshDesk() {
  return Promise.all([
    globalMutate((key) => typeof key === "string" && (THREAD_KEY.test(key) || key === deskPaths.needsYou || key.startsWith("/approvals"))),
    refreshHandoffs(),
  ]);
}

/** Writes in a sample thread refresh only that preview's private cache. */
export function useDeskClient() {
  const sample = useSample();
  const { mutate } = useSWRConfig();
  const refreshSample = useCallback(
    () => mutate((key) => typeof key === "string" && key.startsWith("/desk/threads")),
    [mutate],
  );
  return { deskApi: sample?.desk ?? liveDesk, refreshDesk: sample ? refreshSample : refreshDesk };
}

/** One tenant-stream subscription for the whole Desk: refresh lists when handoffs, approvals or threads change. */
export function useDeskEvents() {
  return useTenantEvents(() => void refreshDesk(), { events: ["handoff", "approval", "thread", "thread.activity", "ready", "resync"] });
}

const WIDE = "(min-width: 1280px)";
// Leave space for both the application rail and the composer at tablet widths.
const MEDIUM = "(min-width: 960px)";

export const useIsWide = () => useMedia(WIDE);
export const useIsMedium = () => useMedia(MEDIUM);

/**
 * The open thread, live. `initial` is what was read on load; the stream resumes from its last `seq`
 * so nothing is missed or doubled. Sending is optimistic: the entry shows at once and is replaced by
 * the stored message when the API answers.
 */
export function useLiveThread(threadId: string, initial: Message[]) {
  const sample = useSample();
  const { deskApi, refreshDesk } = useDeskClient();
  const [state, dispatch] = useReducer(transcriptReducer, initial, (messages) =>
    transcriptReducer(emptyTranscript, { type: "load", messages }),
  );
  const latest = useRef(state);
  useEffect(() => {
    latest.current = state;
  });
  const [startSeq] = useState(() => lastSeq(initial));
  const wasOpen = useRef(false);

  const reread = useCallback(() => {
    void deskApi
      .messages(threadId, 0)
      .then((messages) => dispatch({ type: "load", messages }))
      .catch(() => undefined);
  }, [threadId, deskApi]);

  type Frame = { message?: Message; handoff?: Handoff; message_id?: string; data?: Record<string, unknown> };
  const { status } = useEventStream<Frame>(
    sample ? null : deskPaths.events(threadId),
    (e: StreamEvent<Frame>) => {
      if (e.type === "message" && e.data?.message) dispatch({ type: "message", message: e.data.message });
      else if (e.type === "handoff" && e.data?.handoff) dispatch({ type: "handoff", handoff: e.data.handoff });
      else if (e.type === "choice.resolved" && e.data?.message_id && e.data.data) dispatch({ type: "choice", messageId: e.data.message_id, data: e.data.data });
      else if (e.type === "resync") reread();
    },
    { events: ["message", "handoff", "thread", "choice.resolved", "resync"], initialLastEventId: startSeq ? String(startSeq) : undefined },
  );

  // After a dropped connection: read the thread again. Messages come back with current handoffs,
  // and `handoff` events carry no sequence number, so this is how a missed one is repaired.
  useEffect(() => {
    if (status !== "open") return;
    if (!wasOpen.current) {
      wasOpen.current = true;
      return;
    }
    reread();
  }, [status, reread]);

  const post = useCallback(
    async (id: string, text: string) => {
      try {
        const message = await deskApi.post(threadId, text);
        dispatch({ type: "confirm", localId: id, message });
        if (sample) void refreshDesk();
      } catch (err) {
        dispatch({ type: "fail", localId: id, error: err instanceof Error ? err.message : "The message did not go through." });
      }
    },
    [threadId, deskApi, sample, refreshDesk],
  );

  const send = useCallback(
    (text: string) => {
      const entry = optimisticEntry(threadId, text);
      dispatch({ type: "optimistic", entry });
      return post(entry.id, text);
    },
    [threadId, post],
  );

  const review = useCallback(async (body: ReviewRequest) => {
    const message = await deskApi.review(threadId, body);
    dispatch({ type: "message", message });
    // A review commits both the request and its ticket. Catch up if the live stream is down.
    if (status !== "open") reread();
  }, [threadId, status, reread, deskApi]);

  const retry = useCallback(
    (id: string) => {
      const entry = latest.current.entries.find((e) => e.id === id);
      if (!entry) return;
      dispatch({ type: "retry", localId: id });
      void post(id, entry.body);
    },
    [post],
  );

  const discard = useCallback((id: string) => dispatch({ type: "discard", localId: id }), []);
  const applyHandoff = useCallback((handoff: Handoff) => dispatch({ type: "handoff", handoff }), []);

  return { state, status, send, review, retry, discard, applyHandoff };
}
