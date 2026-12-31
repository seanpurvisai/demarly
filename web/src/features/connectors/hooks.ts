"use client";
// SWR hooks, live updates and the connect flow for the connectors feature.
import { useCallback, useRef, useState } from "react";
import { mutate as globalMutate } from "swr";

import { useToast } from "@/components/ui/toast";
import { httpUrlOrNull } from "@/lib/safe-url";
import { useEventStream } from "@/lib/sse";
import { useApi } from "@/lib/swr";

import { connectorsApi, paths } from "./api";
import { useConnectorsDemo } from "./demo-context";
import type { AgentLink, Approval, Connection, Grant, ProviderInfo, Tool, Toolkit } from "./types";

export function useProvider() {
  return useApi<ProviderInfo>(paths.provider);
}

export function useConnections() {
  return useApi<Connection[]>(paths.connections);
}

export function useToolkits(q: string) {
  return useApi<Toolkit[]>(paths.toolkits(q), { keepPreviousData: true });
}

export function useConnectionTools(connectionId: string | null) {
  return useApi<Tool[]>(connectionId ? paths.tools(connectionId) : null);
}

export function useGrants() {
  return useApi<Grant[]>(paths.grants);
}

export function useLinks() {
  return useApi<AgentLink[]>(paths.links);
}

/** Approvals, newest first. `status` of undefined means all. */
export function useApprovals(status?: "pending" | "approved") {
  return useApi<Approval[]>(paths.approvals(status));
}

/** Revalidate every cached connectors or approvals read. */
export function refreshConnectors() {
  return globalMutate((key) => typeof key === "string" && key.startsWith("/connectors/"));
}
export function refreshApprovals() {
  return globalMutate((key) => typeof key === "string" && key.startsWith("/approvals"));
}

/**
 * Reload both lists on reconnect or resync. A decision may have been recorded while offline.
 * Mount it once per page; hooks that need live data (usePendingApprovals) mount it for you.
 */
export function useConnectorEvents(enabled = true) {
  const demo = useConnectorsDemo();
  return useEventStream(
    "/events",
    (e) => {
      const reload = e.type === "ready" || e.type === "resync";
      if (reload || e.type === "approval") void refreshApprovals();
      if (reload || e.type === "connection") void refreshConnectors();
    },
    { enabled: enabled && !demo, events: ["approval", "connection", "ready", "resync"] },
  );
}

/**
 * Approvals waiting for the user, kept live. For the Desk UI:
 *   const { approvals, count } = usePendingApprovals();
 * Pass `{ live: false }` when another hook on the page already subscribes.
 */
export function usePendingApprovals({ live = true }: { live?: boolean } = {}) {
  useConnectorEvents(live);
  const { data, error, isLoading, mutate } = useApprovals("pending");
  const approvals = data ?? [];
  return { approvals, count: approvals.length, error, isLoading, mutate };
}

/** Where the provider sends the browser back to after sign-in. */
export function connectorsReturnUrl(): string {
  return `${window.location.origin}/connectors`;
}

/**
 * Start (or restart) a connection. A redirect sends the browser to the provider; the fake provider
 * connects at once. One request at a time; `busyKey` is the toolkit being connected.
 */
export function useConnect() {
  const { toast } = useToast();
  const demo = useConnectorsDemo();
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const inFlight = useRef(false);

  const connect = useCallback(
    async (toolkit: string, label: string) => {
      if (demo) return demo.blocked();
      if (inFlight.current) return;
      inFlight.current = true;
      setBusyKey(toolkit);
      let leaving = false;
      try {
        const res = await connectorsApi.connect(toolkit, connectorsReturnUrl());
        if (res.redirect_url) {
          const url = httpUrlOrNull(res.redirect_url);
          if (!url) throw new Error("The sign-in address from the provider was not valid. Nothing was connected.");
          leaving = true;
          window.location.assign(url);
          return;
        }
        await refreshConnectors();
        toast({ title: `${label} connected`, tone: "success" });
      } catch (err) {
        toast({
          title: `Could not connect ${label}`,
          description: err instanceof Error ? err.message : undefined,
          tone: "danger",
        });
      } finally {
        if (!leaving) {
          inFlight.current = false;
          setBusyKey(null);
        }
      }
    },
    [demo, toast],
  );

  return { connect, busyKey };
}
