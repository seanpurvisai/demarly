"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";

import { Button } from "@/components/ui/button";
import { Page } from "@/components/ui/page";
import { PageHeader } from "@/components/ui/page-header";
import { SURFACES } from "@/lib/brand";

import { AgentLogo } from "./agent-logo";
import { AgentDetail } from "./agent-detail";
import { ManagedMark } from "./managed-mark";
import { isManaged, managedColor } from "./managed-model";
import { useAgent, useAgentEvents } from "./hooks";

export function AgentPage({ id }: { id: string }) {
  const router = useRouter();
  const { data: agent } = useAgent(id);
  useAgentEvents();
  return (
    <Page width="narrow">
      <PageHeader
        slug={SURFACES.agents}
        title={
          agent ? (
            <span className="flex items-center gap-3">
              {/* A Demarly-run agent wears its emblem at 48px; other agents keep their product tile. */}
              {isManaged(agent) ? <ManagedMark size={48} color={managedColor(agent.managed)} /> : <AgentLogo {...agent} size={44} />}
              {agent.name}
            </span>
          ) : (
            "Agent"
          )
        }
        description={agent?.title || undefined}
        actions={
          <Button variant="secondary" render={<Link href="/agents" />} nativeButton={false}>
            Back to the map
          </Button>
        }
      />
      <AgentDetail id={id} onDeleted={() => router.push("/agents")} />
    </Page>
  );
}
