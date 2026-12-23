"use client";
import { Panel, PanelBody, PanelHeader, PanelTitle } from "@/components/ui/card";
import { CodeBlock } from "@/components/ui/code-block";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { StatusPill } from "@/components/ui/status-pill";
import { ORCHESTRATOR_NAME } from "@/lib/brand";

import { ErrorNotice } from "@/features/agents/error-notice";
import { useMeInfo } from "@/features/agents/hooks";
import type { MeInfo } from "@/features/agents/types";

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1 border-b border-rule py-2.5 last:border-b-0">
      <dt className="w-44 shrink-0 text-small font-semibold">{label}</dt>
      <dd className="min-w-0 flex-1 text-small text-muted-foreground">{children}</dd>
    </div>
  );
}

function Feature({ label, on, onNote, offNote }: { label: string; on: boolean; onNote: string; offNote: string }) {
  return (
    <Row label={label}>
      <span className="flex flex-wrap items-center gap-3">
        <StatusPill status={on ? "connected" : "offline"} label={on ? "Configured" : "Not configured"} variant="plain" />
        <span>{on ? onNote : offNote}</span>
      </span>
    </Row>
  );
}

export function WorkspaceTab() {
  const { data, error, isLoading, mutate } = useMeInfo();
  if (error && !data) return <ErrorNotice error={error} what="workspace details" onRetry={() => void mutate()} />;
  if (isLoading || !data) return <Skeleton className="h-64 w-full" />;
  return <WorkspaceBody me={data} />;
}

function WorkspaceBody({ me }: { me: MeInfo }) {
  const local = me.auth_mode === "local";
  return (
    <div className="flex flex-col gap-6">
      <Panel>
        <PanelHeader>
          <PanelTitle>Workspace</PanelTitle>
        </PanelHeader>
        <PanelBody>
          <dl>
            <Row label="Name">{me.tenant.name}</Row>
            <Row label="Owner">
              {me.user.name ? `${me.user.name}, ` : ""}
              {me.user.email}
            </Row>
            <Row label="Time zone">{me.tenant.timezone}</Row>
            <Row label="Sign-in">
              {local
                ? "Local mode. There is one owner and no sign-in: whoever can open this page is the owner. Everything runs on this machine."
                : "Signed in through your account provider."}
            </Row>
            <Row label="Version">
              <span className="tabular">{me.version}</span>
            </Row>
          </dl>
        </PanelBody>
      </Panel>

      <Panel>
        <PanelHeader>
          <PanelTitle>Optional features</PanelTitle>
        </PanelHeader>
        <PanelBody>
          <p className="mb-2 text-small text-muted-foreground">These switch on when their settings are present in the API&rsquo;s environment. Everything works without them.</p>
          <dl>
            <Feature label="Connectors" on={me.features.composio} onNote="Real apps through Composio." offNote="Built-in apps only, so nothing leaves this machine." />
            <Feature label="Routing model" on={me.features.router_model} onNote={`${ORCHESTRATOR_NAME} asks a model to choose the agent.`} offNote={`${ORCHESTRATOR_NAME} routes with rules and shows a choice card.`} />
            <Feature label="Semantic search" on={me.features.embeddings} onNote="Knowledge search matches by meaning as well as words." offNote="Knowledge search matches words only." />
            <Feature label="Local agent addresses" on={me.features.local_agent_urls} onNote="Agents may sit at localhost addresses." offNote="Agent addresses must be public https." />
          </dl>
        </PanelBody>
      </Panel>

      <Panel>
        <PanelHeader>
          <PanelTitle>This installation</PanelTitle>
        </PanelHeader>
        <PanelBody>
          <dl>
            <Row label="Agent adapters">
              <span className="flex flex-wrap gap-1">
                {me.installed.adapters.length ? me.installed.adapters.map((a) => <Badge key={a}>{a}</Badge>) : "None installed"}
              </span>
            </Row>
            <Row label="Connection endpoint">{me.installed.mcp_endpoint ? `On, with ${me.installed.mcp_tools.length} tools.` : "Not running."}</Row>
          </dl>
          <div className="mt-3">
            <CodeBlock label="Public API address" code={me.public_api_url} />
          </div>
        </PanelBody>
      </Panel>
    </div>
  );
}
