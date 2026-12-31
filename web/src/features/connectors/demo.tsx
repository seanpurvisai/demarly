"use client";
// The connectors screens on synthetic data, for pages that have no signed-in user.
//
//   <Suspense><ConnectorsDemo /></Suspense>                      // the whole page
//   <ConnectorsDemoProvider><ApprovalCard … /></ConnectorsDemoProvider>
//
// Reads come from `data` through a private SWR cache. Writes, sign-in and live events never reach the
// API. Import this file only from demo pages: it carries the bundled app marks.
import {
  siAirtable, siAsana, siCalendly, siFacebook, siFigma, siGithub, siGmail, siGooglecalendar, siGoogledocs, siGoogledrive,
  siGooglemeet, siGooglesheets, siHubspot, siInstagram, siLinear, siNotion, siStripe, siYoutube, siZoom,
} from "simple-icons";
import { useMemo, useState, type ReactNode } from "react";
import { SWRConfig } from "swr";

import { useToast } from "@/components/ui/toast";
import { ApiError } from "@/lib/api";

import { paths } from "./api";
import { ConnectorsView } from "./connectors-view";
import { ConnectorsDemoContext, type ConnectorsDemo as Demo } from "./demo-context";
import { archivedMarks } from "./demo-marks";
import { sampleConnectorsData, type ConnectorsDemoData } from "./demo-data";
import type { AgentLink, Connection, ProviderInfo, Toolkit } from "./types";

const MARKS = new Map([
  ...archivedMarks,
  siAirtable, siAsana, siCalendly, siFacebook, siFigma, siGithub, siGmail, siGooglecalendar, siGoogledocs, siGoogledrive,
  siGooglemeet, siGooglesheets, siHubspot, siInstagram, siLinear, siNotion, siStripe, siYoutube, siZoom,
].map((icon) => [icon.slug, icon]));

function mark(toolkit: string): ReactNode {
  const icon = MARKS.get(toolkit);
  if (!icon) return null;
  // Black marks follow the text colour so they stay visible on the dark theme.
  const black = icon === siGithub || icon === siNotion || icon.slug === "slack";
  return (
    <svg viewBox="0 0 24 24" className="size-[60%]" fill={black ? "currentColor" : `#${icon.hex}`}>
      <path d={icon.path} />
    </svg>
  );
}

/** Answers the same paths as the API. Blanks out identity fields even when the data carries them. */
export function demoFetcher(data: ConnectorsDemoData) {
  const connections: Connection[] = data.connections.map((c) => ({ ...c, account_label: null, logo_url: null }));
  const reads = new Map<string, unknown>([
    [paths.provider, { name: "composio", configured: true, note: null } satisfies ProviderInfo],
    [paths.connections, connections],
    [paths.toolkits(), data.toolkits.map((t): Toolkit => ({
      ...t, logo_url: null, auth: "oauth", available: true, connection_id: connections.find((c) => c.toolkit === t.key)?.id ?? null,
    }))],
    [paths.links, data.links.map((l): AgentLink => ({ ...l, mcp_url: "", wake: null }))],
    [paths.grants, data.grants],
    [paths.approvals(), data.approvals],
    [paths.approvals("pending"), data.approvals.filter((a) => a.status === "pending")],
    [paths.approvals("approved"), data.approvals.filter((a) => a.status === "approved")],
    ...connections.map((c) => [paths.tools(c.id), data.tools[c.toolkit] ?? []] as const),
  ]);
  return async (path: string) => {
    if (!reads.has(path)) throw new ApiError(404, "demo_only", "This is not available here.");
    return reads.get(path);
  };
}

export function ConnectorsDemoProvider({ data, children }: { data?: ConnectorsDemoData; children: ReactNode }) {
  const { toast } = useToast();
  const [sample] = useState(() => sampleConnectorsData());
  const source = data ?? sample;
  const swr = useMemo(() => ({ fetcher: demoFetcher(source), provider: () => new Map(), revalidateOnFocus: false }), [source]);
  const demo = useMemo<Demo>(() => ({
    mark,
    blocked: () => void toast({ title: "Nothing was changed", description: "Sign in to your own workspace to do this for real." }),
  }), [toast]);
  return (
    <ConnectorsDemoContext.Provider value={demo}>
      <SWRConfig value={swr}>{children}</SWRConfig>
    </ConnectorsDemoContext.Provider>
  );
}

export function ConnectorsDemo({ data }: { data?: ConnectorsDemoData }) {
  return (
    <ConnectorsDemoProvider data={data}>
      <ConnectorsView />
    </ConnectorsDemoProvider>
  );
}
