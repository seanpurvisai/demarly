"use client";
// Live state for the connect screen: the attempt from the API (fetched on load, on reconnect and
// near its deadline) kept current by tenant SSE, plus the small local record that lets progress
// survive a reload or a second tab.
import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { useSWRConfig } from "swr";

import { useEventStream, type StreamEvent } from "@/lib/sse";
import { useApi } from "@/lib/swr";

import { useRefreshAgents } from "../hooks";
import type { ConnectAttempt } from "../types";
import { EMPTY_PROGRESS, STORE_KEY, isLive, newerAttempt, parseProgress, type SavedProgress } from "./connect-model";

export const attemptKey = (id: string) => `/connect-attempts/${id}`;
export const ATTEMPTS_KEY = "/connect-attempts";

// ---- saved progress ---------------------------------------------------------------------------

const listeners = new Set<() => void>();
let cachedRaw: string | null | undefined;
let cached: SavedProgress = EMPTY_PROGRESS;

function readRaw(): string | null {
  try {
    return window.localStorage.getItem(STORE_KEY);
  } catch {
    return null;
  }
}

function snapshot(): SavedProgress {
  const raw = readRaw();
  if (raw !== cachedRaw) {
    cachedRaw = raw;
    cached = parseProgress(raw);
  }
  return cached;
}

function subscribe(cb: () => void) {
  listeners.add(cb);
  const onStorage = (e: StorageEvent) => {
    if (e.key === STORE_KEY) cb();
  };
  window.addEventListener("storage", onStorage);
  return () => {
    listeners.delete(cb);
    window.removeEventListener("storage", onStorage);
  };
}

/** Local progress shared by every tab on this browser (the `storage` event keeps tabs in step). */
export function useSavedProgress(): [SavedProgress, (fn: (p: SavedProgress) => SavedProgress) => void] {
  const value = useSyncExternalStore(subscribe, snapshot, () => EMPTY_PROGRESS);
  const update = useCallback((fn: (p: SavedProgress) => SavedProgress) => {
    const next = fn(snapshot());
    try {
      window.localStorage.setItem(STORE_KEY, JSON.stringify(next));
    } catch {
      // Private mode or blocked storage: progress still lives in the URL and the API.
    }
    cachedRaw = undefined;
    for (const l of listeners) l();
  }, []);
  return [value, update];
}

// ---- attempts ---------------------------------------------------------------------------------

export function useAttempt(id: string | null) {
  const res = useApi<ConnectAttempt>(id ? attemptKey(id) : null, {
    // SSE is the fast path; a slow poll covers a missed event while setup is live.
    refreshInterval: (a) => (isLive(a) ? 20_000 : 0),
  });
  const { data, mutate } = res;

  // Ask again just after the registration deadline so the API can report expiry.
  const deadline = data && isLive(data) && data.phase !== "testing_wake" ? Date.parse(data.expires_at) : null;
  const checkDeadline = data?.phase === "testing_wake" && data.delivery_check_expires_at ? Date.parse(data.delivery_check_expires_at) : null;
  useEffect(() => {
    const at = checkDeadline ?? deadline;
    if (at === null || Number.isNaN(at)) return;
    const wait = Math.max(0, at - Date.now()) + 1500;
    if (wait > 2 ** 31 - 1) return;
    const t = setTimeout(() => void mutate(), wait);
    return () => clearTimeout(t);
  }, [deadline, checkDeadline, mutate]);

  return res;
}

export function useLiveAttempts() {
  return useApi<ConnectAttempt[]>(ATTEMPTS_KEY);
}

/** One tenant event stream for the screen: attempt changes and new cards. */
export function useConnectEvents() {
  const { mutate } = useSWRConfig();
  const refreshAgents = useRefreshAgents();
  const { status } = useEventStream(
    "/events",
    (e: StreamEvent) => {
      if (e.type === "connect_attempt") {
        const attempt = (e.data as { attempt?: ConnectAttempt } | null)?.attempt;
        if (!attempt?.id) return;
        void mutate(attemptKey(attempt.id), (prev?: ConnectAttempt) => newerAttempt(prev, attempt, true), { revalidate: false });
        // The event withholds owner-only text (a fresh VPS code): read the owner view too.
        void mutate(attemptKey(attempt.id));
        void mutate(ATTEMPTS_KEY);
      } else {
        void refreshAgents();
      }
    },
    { events: ["connect_attempt", "agent", "link"] },
  );

  // Attempt events are transient: refetch every attempt view after the stream (re)opens.
  const wasOpen = useRef(false);
  useEffect(() => {
    if (status === "open") {
      if (wasOpen.current) void mutate((key) => typeof key === "string" && key.startsWith(ATTEMPTS_KEY));
      wasOpen.current = true;
    }
  }, [status, mutate]);
  return status;
}

/** Ticks every `ms` so countdowns stay fresh. */
export function useNow(ms = 15_000) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), ms);
    return () => clearInterval(t);
  }, [ms]);
  return now;
}
