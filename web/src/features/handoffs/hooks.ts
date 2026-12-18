"use client";
// SWR hooks and live updates for handoffs.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { mutate as globalMutate } from "swr";

import { useEventStream, type StreamEvent } from "@/lib/sse";
import { useApi } from "@/lib/swr";

import { handoffPaths } from "./api";
import { isInFlight } from "./logic";
import type { Handoff, HandoffListQuery } from "./types";

export function useHandoff(id: string | null) {
  return useApi<Handoff>(id ? handoffPaths.one(id) : null);
}

export function useHandoffs(query: HandoffListQuery | null) {
  return useApi<Handoff[]>(query ? handoffPaths.list(query) : null);
}

/** Revalidate every cached handoff read (lists and single handoffs). */
export function refreshHandoffs() {
  return globalMutate((key) => typeof key === "string" && (key.startsWith("/handoffs") || key.startsWith("/needs-you")));
}

/** A ticking clock for elapsed times. Stays still when `active` is false. */
export function useNow(active: boolean, everyMs = 1000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active) return;
    const tick = () => setNow(Date.now());
    tick();
    const timer = setInterval(tick, everyMs);
    return () => clearInterval(timer);
  }, [active, everyMs]);
  return now;
}

/**
 * Subscribe to the tenant stream and call `onChange` (debounced) when a handoff, approval or thread
 * event arrives. `/events` carries the whole workspace, so one subscription per view is enough.
 */
export function useTenantEvents(onChange: (event: StreamEvent<unknown>) => void, options: { enabled?: boolean; events?: string[] } = {}) {
  const { enabled = true, events = ["handoff", "approval"] } = options;
  const handler = useRef(onChange);
  useEffect(() => {
    handler.current = onChange;
  });
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
    },
    [],
  );
  const onEvent = useCallback((e: StreamEvent<unknown>) => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => handler.current(e), 250);
  }, []);
  return useEventStream<unknown>("/events", onEvent, { enabled, events });
}

/** Handoffs in sent, accepted, working, needs_input or stop_requested, kept live. Empty when the API has no handoffs route. */
export function useActiveHandoffs(): Handoff[] {
  const { data, mutate } = useHandoffs({ state: "open", limit: 200 });
  useTenantEvents(() => void mutate(), { events: ["handoff"] });
  return useMemo(() => (data ?? []).filter((h) => isInFlight(h.state)), [data]);
}

/** Ids of agents with a handoff in flight, kept live. */
export function useInFlightAgentIds(): Set<string> {
  const active = useActiveHandoffs();
  return useMemo(() => new Set(active.flatMap((h) => (h.agent_id ? [h.agent_id] : []))), [active]);
}
