"use client";
// Everything about one agent. Used as the page body at /agents/[id] and inside the side sheet
// opened from the map and list.
import { Check, Minus, TriangleAlert, X } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { FormField } from "@/components/ui/form-field";
import { IdTag } from "@/components/ui/id-tag";
import { Notice } from "@/components/ui/notice";
import { SectionSlug } from "@/components/ui/section-slug";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { StatusPill } from "@/components/ui/status-pill";
import { Textarea } from "@/components/ui/textarea";
import { Input } from "@/components/ui/input";
import { useToast } from "@/components/ui/toast";
import { Working } from "@/components/ui/working";
import { isApiError } from "@/lib/api";
import { formatRelative } from "@/lib/format";
import { ORCHESTRATOR_NAME } from "@/lib/brand";
import { RecentHandoffs } from "@/features/handoffs/recent-handoffs";

import { AgentName } from "./agent-name";
import { ProductPicker } from "./product-picker";
import { resolveProduct, type AgentProduct } from "./products";
import { agentsApi } from "./api";
import { ConfigFields } from "./config-form";
import { DoorbellPanel } from "./doorbell-panel";
import {
  ADAPTER_LABEL,
  ADAPTER_LINE,
  WHERE_LABEL,
  capabilityWords,
  cleanConfig,
  descendantIds,
  initialConfigValues,
  missingRequired,
  secretsPayload,
  type ConfigValues,
} from "./contract";
import { ErrorNotice, actionMessage } from "./error-notice";
import { useAdapters, useAgent, useAgents, useRefreshAgents } from "./hooks";
import { LinkPicker } from "./link-picker";
import { EmblemEmpty } from "./emblem-empty";
import { ManagedRuntime } from "./managed-controls";
import { managedPatch, managedPill } from "./managed-model";
import { BridgeAgentNote } from "@/features/bridge/bridge-link-section";
import { RoutinesSection } from "./routines";
import { ComputerPanel } from "./computer";
import type { AdapterType, Agent, TestResult } from "./types";

export function AgentDetail({ id, onDeleted }: { id: string; onDeleted?: () => void }) {
  const { data: agent, error, isLoading, mutate } = useAgent(id);
  if (error && !agent) {
    if (error.status === 404) {
      return (
        <Notice tone="neutral" title="This agent is gone" live action={<Button variant="secondary" size="sm" render={<Link href="/agents" />} nativeButton={false}>Back to the map</Button>}>
          It may have been deleted from another window.
        </Notice>
      );
    }
    return <ErrorNotice error={error} what="this agent" onRetry={() => void mutate()} />;
  }
  if (isLoading || !agent) {
    return (
      <div className="flex flex-col gap-4" aria-busy="true">
        <Skeleton className="h-6 w-1/2" />
        <Skeleton className="h-9 w-full" />
        <Skeleton className="h-24 w-full" />
        <Skeleton className="h-9 w-2/3" />
      </div>
    );
  }
  return <AgentForm key={agent.id} agent={agent} onDeleted={onDeleted} />;
}

function AgentForm({ agent, onDeleted }: { agent: Agent; onDeleted?: () => void }) {
  const { toast } = useToast();
  const refresh = useRefreshAgents();
  const { data: allAgents } = useAgents();
  const { data: adapters } = useAdapters();
  const orchestrator = agent.is_orchestrator;
  // A Demarly-run agent: its link, adapter, test and pause belong to the server, so those controls give way
  // to the managed ones. `managed` is the server's view of its computer (null only on an older API).
  const managedAgent = agent.adapter_type === "boat_managed" && !orchestrator;
  const managed = managedAgent ? (agent.managed ?? null) : null;
  const headerPill = managed ? managedPill(managed) : null;

  const [name, setName] = useState(agent.name);
  const [modelId, setModelId] = useState(managed?.model_id ?? "");
  const [colorId, setColorId] = useState(managed?.color ?? "");
  const [title, setTitle] = useState(agent.title);
  const [capabilities, setCapabilities] = useState(agent.capabilities);
  const [reportsTo, setReportsTo] = useState<string | null>(agent.reports_to);
  const [linkId, setLinkId] = useState<string | null>(agent.link_id);
  const [linkKind, setLinkKind] = useState(agent.link_kind);
  const [product, setProduct] = useState<AgentProduct | undefined>(agent.adapter_config.product ? resolveProduct(agent) as AgentProduct : undefined);
  const [adapterType, setAdapterType] = useState<AdapterType>(agent.adapter_type);
  const adapter = adapters?.find((a) => a.type === adapterType);
  const schema = adapter?.config_schema ?? [];
  const [config, setConfig] = useState<ConfigValues>({ values: agent.adapter_config ?? {}, secrets: {} });
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [busy, setBusy] = useState(false);
  const [testing, setTesting] = useState(false);
  const [test, setTest] = useState<TestResult | null>(null);
  const [testError, setTestError] = useState<string | null>(null);

  const blocked = allAgents ? descendantIds(allAgents, agent.id) : new Set([agent.id]);
  const managers = (allAgents ?? []).filter((a) => !blocked.has(a.id));
  const managerItems = Object.fromEntries(managers.map((m) => [m.id, m.name]));
  // The managed adapter is made by Create an agent, never chosen here.
  const installed = (adapters ?? []).filter((a) => (a.installed || a.type === agent.adapter_type) && (managedAgent || a.type !== "boat_managed"));
  const adapterItems = Object.fromEntries(installed.map((a) => [a.type, ADAPTER_LABEL[a.type]]));
  if (!adapterItems[agent.adapter_type]) adapterItems[agent.adapter_type] = ADAPTER_LABEL[agent.adapter_type];

  const missing = orchestrator || managedAgent ? [] : missingRequired(schema, config, agent.secret_names);
  const nameError = name.trim() ? undefined : "Give this agent a name.";
  // Managed agents take name, model and colour through their own route and the rest through the usual one.
  const managedChanges = managed ? managedPatch({ name: agent.name, managed }, { name, model_id: modelId, color: colorId }) : {};
  const orgChanges = {
    ...(title !== agent.title ? { title: title.trim() } : {}),
    ...(capabilities.trim() !== agent.capabilities ? { capabilities: capabilities.trim() } : {}),
    ...(reportsTo !== agent.reports_to ? { reports_to: reportsTo } : {}),
  };
  const managedDirty = Object.keys(managedChanges).length + Object.keys(orgChanges).length > 0;

  const changeAdapter = (t: AdapterType) => {
    setAdapterType(t);
    const next = adapters?.find((a) => a.type === t);
    setConfig({ values: t === agent.adapter_type ? (agent.adapter_config ?? {}) : initialConfigValues(next?.config_schema ?? []), secrets: {} });
  };

  const save = async () => {
    if (nameError) return;
    setSaving(true);
    setSaveError(null);
    try {
      if (managedAgent) {
        // Two routes, so a failure on the second leaves the first saved: refresh either way to show what stuck.
        try {
          if (Object.keys(managedChanges).length) await agentsApi.updateManaged(agent.id, managedChanges);
          if (Object.keys(orgChanges).length) await agentsApi.updateAgent(agent.id, orgChanges);
        } finally {
          await refresh();
        }
        toast({ title: "Saved", tone: "success" });
        return;
      }
      const body = orchestrator
        ? { name: name.trim(), title: title.trim(), capabilities: capabilities.trim() }
        : {
            name: name.trim(),
            title: title.trim(),
            capabilities: capabilities.trim(),
            reports_to: reportsTo,
            link_id: linkId,
            adapter_type: adapterType,
            product: product ?? null,
            adapter_config: cleanConfig(schema, { ...initialConfigValues(schema, agent.adapter_config), ...config.values }),
            secrets: secretsPayload(config),
          };
      await agentsApi.updateAgent(agent.id, body);
      setConfig((c) => ({ ...c, secrets: {} }));
      await refresh();
      toast({ title: "Saved", tone: "success" });
    } catch (err) {
      setSaveError(isApiError(err, "reporting_cycle") ? "That would make two agents report to each other. Pick someone else." : actionMessage(err));
    } finally {
      setSaving(false);
    }
  };

  const runTest = async () => {
    setTesting(true);
    setTest(null);
    setTestError(null);
    try {
      setTest(await agentsApi.testAgent(agent.id));
    } catch (err) {
      setTestError(isApiError(err, "adapter_not_installed") ? "This kind of agent is not installed on the API yet, so there is nothing to test." : actionMessage(err));
    } finally {
      setTesting(false);
    }
  };

  const togglePause = async () => {
    setBusy(true);
    try {
      if (agent.status === "paused") await agentsApi.resumeAgent(agent.id);
      else await agentsApi.pauseAgent(agent.id);
      await refresh();
      toast({ title: agent.status === "paused" ? `${agent.name} resumed` : `${agent.name} paused`, tone: "success" });
    } catch (err) {
      toast({ title: "Could not change status", description: actionMessage(err), tone: "danger" });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex flex-col gap-8">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        {/* Setup and runtime state outrank work status: "Setting up" must not read as "Offline". */}
        {headerPill ? <StatusPill status={headerPill.status} label={headerPill.label} /> : <StatusPill status={agent.status} />}
        <IdTag id={agent.public_id} copyable />
        {!orchestrator ? <span className="text-small text-muted-foreground">{WHERE_LABEL[agent.where]}</span> : null}
        {/* Bridge agents are not stamped by the API; the bridge note below shows when the bridge was last heard from. */}
        {agent.adapter_type !== "bridge" ? (
          <span className="text-small text-muted-foreground tabular" title={agent.last_seen_at ?? undefined}>
            {agent.last_seen_at ? `Last seen ${formatRelative(agent.last_seen_at)}` : "Not seen yet"}
          </span>
        ) : null}
      </div>

      {!orchestrator && agent.adapter_type === "bridge" ? <BridgeAgentNote linkId={agent.link_id} /> : null}

      {orchestrator ? (
        <Notice title={`${agent.name} is the root of the map`}>
          Work starts here. {ORCHESTRATOR_NAME} reads what each agent below can do and decides where to send it. It cannot be deleted or moved under another agent.
        </Notice>
      ) : null}

      <section className="flex flex-col gap-4" aria-label="About this agent">
        <SectionSlug>About</SectionSlug>
        <FormField label="Name" error={nameError} required>
          <Input value={name} onChange={(e) => setName(e.target.value)} maxLength={80} />
        </FormField>
        {!orchestrator && !managedAgent && <ProductPicker value={product ?? resolveProduct({ link_kind: linkKind })} onChange={setProduct} />}
        <FormField label="Title" hint="A short role, such as “Research” or “Code review”." optional>
          <Input value={title} onChange={(e) => setTitle(e.target.value)} maxLength={120} />
        </FormField>
        <FormField
          label="What it is good at"
          hint={`${ORCHESTRATOR_NAME} reads this paragraph to decide what to send here. Say what it does well, what tools it has and what it should not be asked.`}
        >
          <Textarea value={capabilities} onChange={(e) => setCapabilities(e.target.value)} rows={4} />
        </FormField>
      </section>

      {!orchestrator ? (
        <>
          <section className="flex flex-col gap-4" aria-label="Place on the map">
            <SectionSlug>On the map</SectionSlug>
            <FormField label="Reports to" hint="Sets the line on the map. It does not change what the agent can reach.">
              {(f) => (
                <Select items={managerItems} value={reportsTo} onValueChange={(v) => setReportsTo(v == null ? null : String(v))}>
                  <SelectTrigger {...f}>
                    <SelectValue placeholder="Choose who it reports to" />
                  </SelectTrigger>
                  <SelectContent>
                    {managers.map((m) => (
                      <SelectItem key={m.id} value={m.id}>
                        <AgentName {...m} status={null} />
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              )}
            </FormField>
            {!managedAgent ? (
              <FormField
                label="Link"
                hint="The connection this agent works through. Access is granted to the whole link, so every agent behind it shares the same reach."
              >
                {(f) => <LinkPicker id={f.id} value={linkId} onChange={(id, link) => { setLinkId(id); setLinkKind(link?.kind); }} allowNone />}
              </FormField>
            ) : null}
          </section>

          {managed ? (
            <ManagedRuntime agent={agent} managed={managed} modelId={modelId} colorId={colorId} onModelChange={setModelId} onColorChange={setColorId} />
          ) : managedAgent ? (
            <Notice tone="attention" live title="Its computer details are not available yet">
              This API did not report the setup state of this agent. Try again in a moment.
            </Notice>
          ) : null}

          {managed ? <ComputerPanel agentId={agent.id} agentName={agent.name} /> : null}

          {!managedAgent ? (
          <section className="flex flex-col gap-4" aria-label="How handoffs reach it">
            <SectionSlug>How handoffs reach it</SectionSlug>
            <FormField label="Adapter" hint={ADAPTER_LINE[adapterType]}>
              {(f) => (
                <Select items={adapterItems} value={adapterType} onValueChange={(v) => v && changeAdapter(v as AdapterType)}>
                  <SelectTrigger {...f}>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {Object.entries(adapterItems).map(([value, label]) => (
                      <SelectItem key={value} value={value}>
                        {label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              )}
            </FormField>
            <dl className="flex flex-col border-t border-rule">
              {capabilityWords(adapter?.capabilities ?? (adapterType === agent.adapter_type ? agent.adapter_capabilities : null)).map((c) => (
                <div key={c.label} className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5 border-b border-rule py-2">
                  <dt className="w-44 shrink-0 text-small font-semibold">{c.label[0].toUpperCase() + c.label.slice(1)}: {c.value}</dt>
                  <dd className="min-w-0 flex-1 text-small text-muted-foreground">{c.note}</dd>
                </div>
              ))}
            </dl>
            {adapter && !adapter.installed ? (
              <Notice tone="attention" title="This adapter is not installed on the API yet">
                You can save settings, but handoffs cannot be sent until it is.
              </Notice>
            ) : null}
            <ConfigFields schema={schema} config={config} onChange={setConfig} secretNames={adapterType === agent.adapter_type ? agent.secret_names : []} />
          </section>
          ) : null}
        </>
      ) : null}

      {saveError ? <Notice tone="danger" live title="Could not save">{saveError}</Notice> : null}
      <div className="flex flex-wrap items-center gap-3">
        <Button variant="primary" onClick={save} pending={saving} disabled={!!nameError || missing.length > 0 || (managedAgent && !managedDirty)}>
          Save changes
        </Button>
        {missing.length ? <span className="text-small text-muted-foreground">Still needed: {missing.join(", ")}.</span> : null}
      </div>

      {!orchestrator && !managedAgent ? (
        <section className="flex flex-col gap-3 border-t border-rule pt-6" aria-label="Test connection">
          <SectionSlug>Test connection</SectionSlug>
          <p className="text-small text-muted-foreground">Runs the checks for this kind of agent against what is saved. Nothing is handed off.</p>
          <div>
            <Button onClick={runTest} pending={testing}>
              Test connection
            </Button>
          </div>
          {testing ? <Working label="Checking" /> : null}
          {testError ? <Notice tone="attention" live title="No result">{testError}</Notice> : null}
          {test ? (
            <div aria-live="polite">
              <p className="mb-2 flex items-center gap-2 text-small font-semibold">
                {test.ok ? <Check className="size-4" aria-hidden="true" /> : <TriangleAlert className="size-4 text-attention" aria-hidden="true" />}
                {test.ok ? "Every check passed" : "Some checks did not pass"}
              </p>
              <ul className="border-t border-rule">
                {test.checks.map((c) => (
                  <li key={c.name} className="flex items-start gap-2 border-b border-rule py-2 text-small">
                    {c.ok ? <Check className="mt-0.5 size-4 shrink-0" aria-hidden="true" /> : <X className="mt-0.5 size-4 shrink-0 text-danger" aria-hidden="true" />}
                    <span className="min-w-0 flex-1">
                      <span className="font-semibold">{c.name}</span>
                      <span className="text-muted-foreground"> ({c.ok ? "passed" : "failed"}). {c.detail}</span>
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
        </section>
      ) : null}

      {!orchestrator && agent.adapter_type === "mailbox" && agent.link_id ? (
        <DoorbellPanel agentId={agent.public_id} onChange={() => void refresh()} />
      ) : null}

      {managedAgent ? <RoutinesSection agentId={agent.id} /> : null}

      <section className="flex flex-col gap-3 border-t border-rule pt-6" aria-label="Recent handoffs">
        <SectionSlug>Recent handoffs</SectionSlug>
        {orchestrator ? (
          <p className="flex items-center gap-2 text-small text-muted-foreground">
            <Minus className="size-4" aria-hidden="true" />
            {agent.name} routes work. Handoffs go to the agents below it.
          </p>
        ) : (
          <RecentHandoffs
            agentId={agent.id}
            agentName={agent.name}
            empty={
              managedAgent ? (
                <EmblemEmpty
                  title="No runs yet"
                  description={`Mention ${agent.name} on the desk and it starts work on its own computer. Each run shows here.`}
                />
              ) : undefined
            }
          />
        )}
      </section>

      {!orchestrator && !managedAgent ? (
        <section className="flex flex-wrap items-center gap-3 border-t border-rule pt-6" aria-label="Pause or delete">
          <Button onClick={togglePause} pending={busy}>
            {agent.status === "paused" ? "Resume" : "Pause"}
          </Button>
          <Button variant="danger-ghost" onClick={() => setConfirmDelete(true)}>
            Delete agent
          </Button>
          <p className="basis-full text-caption text-muted-foreground">
            {agent.status === "paused" ? "Paused: nothing is sent to it until you resume." : "Pausing stops new handoffs going to it. Work already sent carries on."}
          </p>
        </section>
      ) : null}

      <ConfirmDialog
        open={confirmDelete}
        onOpenChange={setConfirmDelete}
        title={`Delete ${agent.name}?`}
        description="It leaves the map and nothing more is sent to it. The link it works through stays, and so do other agents on that link."
        confirmLabel="Delete agent"
        destructive
        onConfirm={async () => {
          await agentsApi.deleteAgent(agent.id);
          await refresh();
          toast({ title: `${agent.name} deleted`, tone: "success" });
          onDeleted?.();
        }}
      />
    </div>
  );
}
