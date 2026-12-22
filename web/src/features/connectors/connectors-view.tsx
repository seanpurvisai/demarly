"use client";
import { useSearchParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Notice, type NoticeTone } from "@/components/ui/notice";
import { PageHeader } from "@/components/ui/page-header";
import { Page } from "@/components/ui/page";
import { Tabs, TabsList, TabsPanel, TabsTab } from "@/components/ui/tabs";
import { SURFACES } from "@/lib/brand";

import { ApprovalsTab } from "./approvals-tab";
import { AccessTab } from "./access-tab";
import { BrowseTab } from "./browse-tab";
import { connectorsApi } from "./api";
import { errorMessage } from "./common";
import { useConnectorsDemo } from "./demo-context";
import { refreshConnectors, usePendingApprovals } from "./hooks";

const TABS = ["library", "access", "approvals"] as const;
type TabId = (typeof TABS)[number];

function isTab(v: string | null): v is TabId {
  return !!v && (TABS as readonly string[]).includes(v);
}

type Outcome = { tone: NoticeTone; title: string; body?: string };

export function ConnectorsView() {
  const params = useSearchParams();
  const demo = useConnectorsDemo();
  const [tab, setTab] = useState<TabId>(() => {
    const t = params.get("tab");
    return isTab(t) ? t : "library";
  });
  const [browseQuery, setBrowseQuery] = useState(() => params.get("q") ?? "");
  const [outcome, setOutcome] = useState<Outcome | null>(null);
  const confirmation = useRef<{ id: string; request: ReturnType<typeof connectorsApi.confirm> } | null>(null);
  const { count: waiting } = usePendingApprovals();

  const goto = useCallback((next: TabId) => {
    setTab(next);
    if (typeof window !== "undefined") {
      const url = new URL(window.location.href);
      url.searchParams.set("tab", next);
      if (next !== "library") url.searchParams.delete("q");
      window.history.replaceState(null, "", url.pathname + url.search);
    }
  }, []);

  // Return from the provider's sign-in: ?connection=<id>. Confirm it, show the outcome, clean the URL.
  const connectionId = demo ? null : params.get("connection");
  useEffect(() => {
    if (!connectionId) {
      confirmation.current = null;
      return;
    }
    if (confirmation.current?.id !== connectionId) {
      confirmation.current = { id: connectionId, request: connectorsApi.confirm(connectionId) };
    }
    const request = confirmation.current.request;
    let live = true;
    (async () => {
      try {
        const c = await request;
        if (!live) return;
        if (c.status === "connected") {
          setOutcome({ tone: "success", title: `${c.name} connected${c.account_label ? ` as ${c.account_label}` : ""}.` });
        } else if (c.status === "pending") {
          setOutcome({ tone: "attention", title: `${c.name} is not finished yet.`, body: "Complete the sign-in with the provider, then open this page again." });
        } else {
          setOutcome({ tone: "danger", title: `${c.name} did not connect.`, body: "Try connecting it again from the library." });
        }
      } catch (err) {
        if (live) setOutcome({ tone: "danger", title: "Could not confirm the connection.", body: errorMessage(err) });
      }
      if (!live) return;
      await refreshConnectors();
      if (!live) return;
      setTab("library");
      const url = new URL(window.location.href);
      url.searchParams.delete("connection");
      url.searchParams.set("tab", "library");
      window.history.replaceState(null, "", url.pathname + url.search);
    })();
    return () => {
      live = false;
    };
  }, [connectionId]);

  return (
    <Page>
      <Tabs value={tab} onValueChange={(v) => isTab(v as string) && goto(v as TabId)}>
        <PageHeader
          title={SURFACES.connectors}
          ruled={false}
          className="mb-4 [&>div:first-child]:max-sm:flex-col [&>div:first-child]:max-sm:items-start"
          actions={
            <TabsList aria-label="Connectors" className="w-fit gap-0.5 rounded-[10px] border border-rule bg-surface-muted p-1">
              {TABS.map((value) => (
                <TabsTab key={value} value={value} className="m-0 h-8 rounded-[7px] border-0 px-3 data-active:bg-surface data-active:text-foreground">
                  {{ library: "Library", access: "Access", approvals: "Approvals" }[value]}
                  {value === "approvals" && waiting > 0 && <Badge variant="attention">{waiting}</Badge>}
                </TabsTab>
              ))}
            </TabsList>
          }
        />
        {demo && <p className="mb-4 text-small text-muted-foreground">Sample data. Nothing here is connected to a real account.</p>}
        {outcome ? (
          <Notice
            className="mb-4"
            tone={outcome.tone}
            title={outcome.title}
            live
            action={
              <Button size="sm" variant="ghost" onClick={() => setOutcome(null)}>
                Dismiss
              </Button>
            }
          >
            {outcome.body}
          </Notice>
        ) : null}
        <TabsPanel value="library" className="pt-0">
          <BrowseTab initialQuery={browseQuery} />
        </TabsPanel>
        <TabsPanel value="access">
          <AccessTab />
        </TabsPanel>
        <TabsPanel value="approvals">
          <ApprovalsTab
            onConnect={(toolkit) => {
              setBrowseQuery(toolkit ?? "");
              goto("library");
            }}
          />
        </TabsPanel>
      </Tabs>
    </Page>
  );
}
