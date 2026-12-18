"use client";
// Live updates over Server-Sent Events (SPEC §3 "Events and SSE").
//
//   useEventStream(`/desk/threads/${id}/events`, (e) => mutate(), { enabled: !!id });
//
// - `onEvent` always sees the latest props/state (no need to memoise it).
// - EventSource reconnects by itself after a dropped connection and sends `Last-Event-ID`.
//   When the browser gives up (HTTP error, API restart), this hook opens a new EventSource
//   with backoff (1s, 2s, 4s ... 30s) and passes the last seen id as `?after=`,
//   because EventSource cannot set headers on a fresh connection.
// - Named events: the server may send `event: <type>`; list the types in `events` to receive
//   them. Unnamed events arrive with type "message".
import { useEffect, useEffectEvent, useRef, useState } from "react";

import { api, apiUrl, type Query } from "@/lib/api";

export type StreamEvent<T = unknown> = {
  /** SSE `event:` field, "message" when absent. */
  type: string;
  /** SSE `id:` field ("" when absent). */
  id: string;
  /** `data:` parsed as JSON when possible, otherwise the raw string. */
  data: T;
};

export type StreamStatus = "idle" | "connecting" | "open" | "reconnecting";

export type EventStreamOptions = {
  enabled?: boolean;
  /** Named SSE event types to listen for, in addition to unnamed "message" events. */
  events?: string[];
  query?: Query;
  /** Resume from this id on the first connection (e.g. the last message seq you rendered). */
  initialLastEventId?: string;
};

export const LAST_EVENT_ID_PARAM = "after";

export function parseEventData(raw: string): unknown {
  try {
    return JSON.parse(raw);
  } catch {
    return raw;
  }
}

export function backoffDelay(attempt: number): number {
  return Math.min(30_000, 1000 * 2 ** Math.max(0, attempt));
}

export function useEventStream<T = unknown>(
  path: string | null,
  onEvent: (event: StreamEvent<T>) => void,
  options: EventStreamOptions = {},
): { status: StreamStatus } {
  const { enabled = true, events, query, initialLastEventId } = options;
  const [status, setStatus] = useState<StreamStatus>("idle");
  const lastIdRef = useRef<string>(initialLastEventId ?? "");

  const handle = useEffectEvent((e: MessageEvent<string>) => {
    if (e.lastEventId) lastIdRef.current = e.lastEventId;
    onEvent({ type: e.type || "message", id: e.lastEventId || "", data: parseEventData(e.data) as T });
  });

  const eventsKey = (events ?? []).join(",");
  const queryKey = query ? JSON.stringify(query) : "";

  useEffect(() => {
    if (!enabled || !path || typeof window === "undefined" || typeof EventSource === "undefined") {
      return;
    }
    let source: EventSource | null = null;
    let timer: ReturnType<typeof setTimeout> | null = null;
    let attempt = 0;
    let closed = false;
    const names = eventsKey ? eventsKey.split(",") : [];
    const baseQuery: Query = queryKey ? (JSON.parse(queryKey) as Query) : {};

    const listener = (e: Event) => handle(e as MessageEvent<string>);

    const connect = () => {
      if (closed) return;
      setStatus(attempt === 0 ? "connecting" : "reconnecting");
      const q: Query = { ...baseQuery };
      if (lastIdRef.current) q[LAST_EVENT_ID_PARAM] = lastIdRef.current;
      source = new EventSource(apiUrl(path, q), { withCredentials: true });
      source.onopen = () => {
        attempt = 0;
        setStatus("open");
      };
      source.addEventListener("message", listener);
      for (const name of names) source.addEventListener(name, listener);
      source.onerror = () => {
        if (!source) return;
        if (source.readyState === EventSource.CONNECTING) {
          // Browser is retrying on its own and will send Last-Event-ID.
          setStatus("reconnecting");
          return;
        }
        // CLOSED: the browser gave up. Start a fresh connection with backoff.
        source.close();
        source = null;
        // EventSource doesn't expose HTTP status. Check the session before the next retry.
        void api.get("/me").catch(() => undefined);
        setStatus("reconnecting");
        timer = setTimeout(connect, backoffDelay(attempt++));
      };
    };

    connect();
    return () => {
      closed = true;
      if (timer) clearTimeout(timer);
      source?.close();
      setStatus("idle");
    };
  }, [enabled, path, eventsKey, queryKey]);

  return { status };
}
