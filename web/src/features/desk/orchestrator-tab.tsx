"use client";
// Settings -> Orchestrator model. Three ways to decide where work goes, a form bound to
// /orchestrator/settings with a write-only key, and a box to try a message.
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Notice } from "@/components/ui/notice";
import { SectionSlug } from "@/components/ui/section-slug";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { useToast } from "@/components/ui/toast";
import { useAgents } from "@/features/agents/hooks";
import { LoadError, errorText } from "@/features/handoffs/load-error";
import { isApiError } from "@/lib/api";
import { ORCHESTRATOR_NAME } from "@/lib/brand";
import { formatDuration } from "@/lib/format";
import { cn } from "@/lib/utils";

import { orchestratorApi } from "./api";
import { useOrchestratorSettings } from "./hooks";
import type { OrchestratorMode, OrchestratorSettings, RouteTest } from "./types";

const MODES: { value: OrchestratorMode; title: string; body: string }[] = [
  {
    value: "rules",
    title: "Rules and choice card",
    body: "No model. An @agent mention goes to that agent, a reply goes to the agent already working, and anything else shows a card with the best matches for you to pick from. Nothing leaves this machine.",
  },
  {
    value: "model",
    title: "Your own model",
    body: "Point it at an OpenAI-compatible endpoint and give it a key. It reads your message and the agent cards, then picks. When it is unsure it still shows the choice card.",
  },
];

export function thresholdText(n: number): string {
  return `${Math.round(n * 100)}%`;
}

export function OrchestratorModelTab() {
  const { data, error, isLoading, mutate } = useOrchestratorSettings();

  if (error && !data) {
    if (error.status === 404) {
      return (
        <div className="flex max-w-[40rem] flex-col gap-4">
          <Notice tone="attention" title="The router is not installed on this API">
            {ORCHESTRATOR_NAME} cannot pick an agent for you yet, so there is nothing to set here. Starting a message with @agent-name still hands it to that agent.
          </Notice>
          <ModesExplainer current={null} />
        </div>
      );
    }
    return (
      <div className="max-w-[40rem]">
        <LoadError error={error} what="the orchestrator settings" onRetry={() => void mutate()} />
      </div>
    );
  }
  if (isLoading || !data) {
    return (
      <div className="flex max-w-[40rem] flex-col gap-3" aria-busy="true">
        <Skeleton className="h-5 w-1/2" />
        <Skeleton className="h-24 w-full" />
      </div>
    );
  }
  return (
    <div className="flex max-w-[44rem] flex-col gap-10">
      <ModesExplainer current={data.mode} />
      <SettingsForm key={JSON.stringify(data)} settings={data} onSaved={(s) => void mutate(s, false)} />
      <TryMessage />
    </div>
  );
}

function ModesExplainer({ current }: { current: OrchestratorMode | null }) {
  return (
    <section aria-label="How work is routed" className="flex flex-col gap-3">
      <SectionSlug>How {ORCHESTRATOR_NAME} decides</SectionSlug>
      <ul className="border-t border-rule">
        {MODES.map((m) => (
          <li key={m.value} className={cn("border-b border-rule px-3 py-3", current === m.value && "selected-bar bg-surface")}>
            <p className="text-small font-semibold">
              {m.title}
              {current === m.value ? <span className="font-normal text-muted-foreground"> · in use</span> : null}
            </p>
            <p className="mt-1 text-small text-muted-foreground">{m.body}</p>
          </li>
        ))}
        <li className="border-b border-rule px-3 py-3">
          <p className="text-small font-semibold">An agent you already have as coordinator</p>
          <p className="mt-1 text-small text-muted-foreground">
            This is not a setting here. Give an agent&apos;s link the scope to hand work to other agents (handoffs:delegate, in Settings under Links and tokens) and it can create handoffs itself, through the same connection it already uses.
          </p>
        </li>
      </ul>
    </section>
  );
}

function SettingsForm({ settings, onSaved }: { settings: OrchestratorSettings; onSaved: (s: OrchestratorSettings) => void }) {
  const { toast } = useToast();
  const [mode, setMode] = useState<OrchestratorMode>(settings.mode);
  const [baseUrl, setBaseUrl] = useState(settings.model?.base_url ?? "");
  const [model, setModel] = useState(settings.model?.model ?? "");
  const [key, setKey] = useState("");
  const [threshold, setThreshold] = useState(String(Math.round(settings.confidence_threshold * 100)));
  const [saving, setSaving] = useState(false);
  const [clearing, setClearing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const pct = Number(threshold);
  const thresholdBad = threshold.trim() === "" || !Number.isFinite(pct) || pct < 0 || pct > 100;
  const needsModel = mode === "model";
  const missing = needsModel && (!baseUrl.trim() || !model.trim() || (!key.trim() && !settings.model?.has_key));
  const fromEnv = settings.source === "env";

  const save = async (clearKey = false) => {
    if (thresholdBad) return;
    if (clearKey) setClearing(true);
    else setSaving(true);
    setError(null);
    try {
      const body: Parameters<typeof orchestratorApi.save>[0] = { mode, confidence_threshold: pct / 100 };
      if (needsModel) {
        body.base_url = baseUrl.trim();
        body.model = model.trim();
      }
      if (clearKey) body.api_key = null;
      else if (key.trim()) body.api_key = key.trim();
      const next = await orchestratorApi.save(body);
      setKey("");
      onSaved(next);
      toast({ title: clearKey ? "Key removed" : "Saved", tone: "success" });
    } catch (err) {
      setError(isApiError(err) && err.status === 422 ? "Some fields need attention. Check the endpoint address and the model name." : errorText(err));
    } finally {
      setSaving(false);
      setClearing(false);
    }
  };

  return (
    <form
      className="flex flex-col gap-5"
      onSubmit={(e) => {
        e.preventDefault();
        void save();
      }}
    >
      <SectionSlug>Settings</SectionSlug>
      {fromEnv ? (
        <Notice title="Set through the API's environment">A model is configured with environment variables. Saving here stores a workspace setting that takes over from them.</Notice>
      ) : null}

      <fieldset className="flex flex-col gap-2">
        <legend className="mb-1 text-small font-semibold">Mode</legend>
        {MODES.map((m) => (
          <label key={m.value} className="flex min-h-9 items-start gap-3 text-small">
            <input type="radio" name="orchestrator-mode" value={m.value} checked={mode === m.value} onChange={() => setMode(m.value)} className="mt-1 accent-[var(--primary)]" />
            <span>
              <span className="font-semibold">{m.title}</span>
            </span>
          </label>
        ))}
      </fieldset>

      {needsModel ? (
        <>
          <FormField label="Endpoint" hint="The base URL of an OpenAI-compatible API, such as https://openrouter.ai/api/v1 or a local Ollama address." required>
            <Input value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} placeholder="https://openrouter.ai/api/v1" inputMode="url" autoComplete="off" />
          </FormField>
          <FormField label="Model" hint="The model name the endpoint expects." required>
            <Input value={model} onChange={(e) => setModel(e.target.value)} placeholder="a small, fast model" autoComplete="off" />
          </FormField>
          <FormField
            label="API key"
            hint={settings.model?.has_key ? "A key is saved. It is never shown again. Type a new one to replace it." : "Stored encrypted and never shown again."}
            required={!settings.model?.has_key}
          >
            <Input type="password" value={key} onChange={(e) => setKey(e.target.value)} placeholder={settings.model?.has_key ? "Saved. Type to replace" : ""} autoComplete="new-password" />
          </FormField>
          {settings.model?.has_key ? (
            <div>
              <Button variant="danger-ghost" size="sm" pending={clearing} onClick={() => void save(true)}>
                Remove the saved key
              </Button>
            </div>
          ) : null}
        </>
      ) : null}

      <FormField
        label="Confidence needed to go ahead"
        hint={`Below this, ${ORCHESTRATOR_NAME} shows the choice card instead of guessing. Now ${thresholdText(settings.confidence_threshold)}.`}
        error={thresholdBad ? "Enter a number from 0 to 100." : undefined}
      >
        <Input value={threshold} onChange={(e) => setThreshold(e.target.value)} inputMode="numeric" className="max-w-32" aria-label="Confidence threshold in percent" />
      </FormField>

      {error ? (
        <Notice tone="danger" live title="Could not save">
          {error}
        </Notice>
      ) : null}
      <div className="flex flex-wrap items-center gap-3">
        <Button type="submit" variant="primary" pending={saving} disabled={thresholdBad || missing}>
          Save settings
        </Button>
        {missing ? <span className="text-small text-muted-foreground">Still needed: endpoint, model and a key.</span> : null}
      </div>
    </form>
  );
}

function TryMessage() {
  const { data: agents } = useAgents();
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<RouteTest | null>(null);
  const [error, setError] = useState<string | null>(null);

  const run = async () => {
    if (!message.trim()) return;
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      setResult(await orchestratorApi.test(message.trim()));
    } catch (err) {
      setError(isApiError(err) && err.status === 404 ? "The router is not installed on this API, so there is nothing to test." : errorText(err));
    } finally {
      setBusy(false);
    }
  };

  const d = result?.decision;
  const names = new Map((agents ?? []).map((a) => [a.id, a.name]));
  const recipients = d?.agent_ids?.length
    ? d.agent_ids.map((id) => names.get(id) ?? "an agent").join(", ")
    : d?.agent_name ?? names.get(d?.agent_id ?? "") ?? "an agent";
  return (
    <section aria-label="Try a message" className="flex flex-col gap-3 border-t border-rule pt-6">
      <SectionSlug>Try a message</SectionSlug>
      <p className="text-small text-muted-foreground">Shows what {ORCHESTRATOR_NAME} would decide for a message. Nothing is sent to any agent.</p>
      <FormField label="Message">
        <Textarea value={message} rows={2} onChange={(e) => setMessage(e.target.value)} placeholder="Summarise last week's support tickets" />
      </FormField>
      <div>
        <Button onClick={() => void run()} pending={busy} disabled={!message.trim()}>
          Try it
        </Button>
      </div>
      {error ? (
        <Notice tone="attention" live title="No decision">
          {error}
        </Notice>
      ) : null}
      {result && d ? (
        <div className="flex flex-col gap-3 border-t border-rule pt-3" aria-live="polite">
          <dl className="grid gap-x-8 sm:grid-cols-2">
            <Row label="Decision">
              <span className="font-semibold">
                {d.action === "delegate" ? `Hand off to ${recipients}` : d.action === "clarify" ? "Ask you to choose" : "Answer from its own records"}
              </span>
            </Row>
            <Row label="Confidence">
              <span className="tabular">{thresholdText(d.confidence)}</span>
            </Row>
            <Row label="Took">
              <span className="tabular">{formatDuration(result.latency_ms)}</span>
              <span className="text-muted-foreground"> · {result.used_model ? "model used" : "rules only"}</span>
            </Row>
          </dl>
          {d.reason ? (
            <p className="text-small">
              <span className="font-semibold">Why: </span>
              {d.reason}
            </p>
          ) : null}
          {d.brief ? <p className="border-l-2 border-rule pl-3 text-small break-words whitespace-pre-wrap text-muted-foreground">Brief it would send: {d.brief}</p> : null}
          {d.candidates.length ? (
            <ul className="border-t border-rule" aria-label="Candidates">
              {d.candidates.map((c) => (
                <li key={c.agent_id} className="flex items-center gap-3 border-b border-rule py-2 text-small">
                  <span className="min-w-0 flex-1 truncate font-semibold">{c.name}</span>
                  {typeof c.score === "number" ? (
                    <span className="tabular text-muted-foreground">{c.score <= 1 ? thresholdText(c.score) : c.score}</span>
                  ) : null}
                </li>
              ))}
            </ul>
          ) : d.action === "delegate" ? null : (
            <p className="text-small text-muted-foreground">No agent matched.</p>
          )}
        </div>
      ) : null}
    </section>
  );
}

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-0.5 border-t border-rule py-2">
      <dt className="text-caption font-semibold text-muted-foreground">{label}</dt>
      <dd className="text-small">{children}</dd>
    </div>
  );
}
