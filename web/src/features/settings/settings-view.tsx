"use client";
import { useState } from "react";

import { Page } from "@/components/ui/page";
import { PageHeader } from "@/components/ui/page-header";
import { Tabs, TabsList, TabsPanel, TabsTab } from "@/components/ui/tabs";
import { SURFACES, SYSTEMS_CTA } from "@/lib/brand";
import { useEventStream, type StreamEvent } from "@/lib/sse";

import { useRefreshAgents } from "@/features/agents/hooks";
import { OrchestratorModelTab } from "@/features/desk";
import type { ActivityItem } from "@/features/agents/types";

import { ActivityTab } from "./activity-tab";
import { LinksTab } from "./links-tab";
import { WorkspaceTab } from "./workspace-tab";

/**
 * Settings tabs. To add one (for example the orchestrator model), add a `TabsTab` and a `TabsPanel`
 * with the same value below; the Orchestrator model tab is already reserved.
 */
export function SettingsView() {
  const refresh = useRefreshAgents();
  const [live, setLive] = useState<ActivityItem[]>([]);
  const { status } = useEventStream<unknown>(
    "/events",
    (e: StreamEvent<unknown>) => {
      if (e.type === "activity" && e.data && typeof e.data === "object") {
        const item = e.data as ActivityItem;
        if (typeof item.seq === "number") setLive((cur) => [item, ...cur].slice(0, 200));
      } else {
        void refresh();
      }
    },
    { events: ["activity", "agent", "link"] },
  );

  return (
    <Page>
      <PageHeader title={SURFACES.settings} description="Your workspace, the links agents connect through and what has been happening." ruled={false}>
        <Tabs defaultValue="workspace">
          <TabsList>
            <TabsTab value="workspace">Workspace</TabsTab>
            <TabsTab value="links">Links and tokens</TabsTab>
            <TabsTab value="activity">Activity</TabsTab>
            <TabsTab value="model">Orchestrator model</TabsTab>
          </TabsList>
          <TabsPanel value="workspace" className="pt-6">
            <WorkspaceTab />
          </TabsPanel>
          <TabsPanel value="links" className="pt-6">
            <LinksTab />
          </TabsPanel>
          <TabsPanel value="activity" className="pt-6">
            <ActivityTab live={live} streaming={status === "open"} />
          </TabsPanel>
          <TabsPanel value="model" className="pt-6">
            <OrchestratorModelTab />
          </TabsPanel>
        </Tabs>
      </PageHeader>
      <p className="mt-10 text-small text-muted-foreground">{SYSTEMS_CTA}</p>
    </Page>
  );
}
