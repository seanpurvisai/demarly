"use client";
// One guided panel per tile: numbered steps, one primary action at a time, live phase from the
// attempt API, and the new map card when the agent registers.
import { Check, ChevronDown, Circle, CircleAlert, ExternalLink } from "lucide-react";
import Link from "next/link";
import { useEffect, useId, useRef, useState, type ReactNode } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Notice } from "@/components/ui/notice";
import { StatusPill } from "@/components/ui/status-pill";
import { WorkingDots } from "@/components/ui/working";
import { cn } from "@/lib/utils";

import "../agent-map.css";
import { AgentLogo } from "../agent-logo";
import { agentsApi } from "../api";
import { SCOPE_COPY, WHERE_SHORT } from "../contract";
import { actionMessage } from "../error-notice";
import { useAgent, useLink } from "../hooks";
import { products, resolveProduct } from "../products";
import type { Agent, ConnectAttempt, Scope } from "../types";
import {
  DEFAULT_ACCESS_COPY,
  PRIMARY_LABEL,
  deliveryLabel,
  grokConnectorPrompt,
  grokPromptLink,
  minutesLeft,
  museConnectorMessage,
  progressItems,
  stagesFor,
  vpsMessage,
  type Acted,
  type PanelView,
  type PrimaryAction,
  type Stage,
  type Tile,
} from "./connect-model";

// ---- copy -------------------------------------------------------------------------------------

/** Vendor steps, with the vendor's exact button names in bold. */
function connectorSteps(tile: Tile): ReactNode[] {
  switch (tile.product) {
    case "openai_dot":
      return [
        <>In ChatGPT on the web, open <B>Plugins</B>, then <B>+</B> and <B>Add custom MCP server</B>.</>,
        <>Enter <B>Demarly</B>, paste the URL under <B>Connection</B> and select <B>OAuth</B>.</>,
        <>Acknowledge the warning and choose <B>Create as a plugin</B>.</>,
        <>Install the plugin, choose <B>Connect</B> if asked, then <B>Allow</B> on Demarly&apos;s screen.</>,
      ];
    case "claude_duet":
      return [
        <>On claude.ai open <B>Customize</B>, then <B>Connectors</B>, <B>Add</B>, <B>Custom</B> and <B>Web</B>.</>,
        <>Enter <B>Demarly</B> and paste the URL.</>,
        <>Choose <B>Sign in now</B> and <B>Register automatically</B>, then <B>Add</B>.</>,
        <>Choose <B>Connect</B> if asked, then <B>Allow</B> on Demarly&apos;s screen.</>,
      ];
    case "grok_bot":
      return [
        <>This opens your main Bot with the message filled in. Check it is the Bot you want, then press <B>Send</B>.</>,
        <>Choose <B>Connect</B> or <B>Authenticate</B>, then <B>Allow</B> on Demarly&apos;s screen.</>,
      ];
    case "muse":
      return [
        <>In your personal Muse chat, paste the message and send it.</>,
        <>Open the connection screen Muse offers, then choose <B>Allow</B> on Demarly&apos;s screen.</>,
        <>Muse support for custom connectors is still experimental. If it cannot add one, nothing is changed.</>,
      ];
    default:
      return [];
  }
}

function messageSteps(tile: Tile, grokLink: boolean): ReactNode[] {
  if (tile.family === "terminal") {
    return [
      <>Open a new {tile.where} session{tile.product === "claude_code" ? " in the same folder" : ""} and send the setup message there.</>,
      <>Approve the registration tool if asked. Demarly will show the agent once it checks in.</>,
    ];
  }
  switch (tile.product) {
    case "openai_dot":
      return [<>In your Dot chat, paste the message and send it.</>, <>Approve monitoring if your Dot asks.</>];
    case "claude_duet":
      return [<>In Duet, paste the message and send it.</>, <>Duet checks Demarly when you ask it to.</>];
    case "grok_bot":
      return [
        grokLink
          ? <>Back in the same Bot, press <B>Send</B>.</>
          : <>Back in the same Bot, paste the message and press <B>Send</B>.</>,
        <>Your Bot sets up a check every 10 minutes. Each check uses a Grok run.</>,
      ];
    case "muse":
      return [<>If Muse stopped after you chose Allow, paste this follow-up and send it.</>];
    default:
      return [
        <>Your agent adds Demarly to its MCP settings and reloads. Approve the reload if it asks.</>,
        <>It then registers itself. This page moves on by itself.</>,
      ];
  }
}

function stageTitle(tile: Tile, stage: Stage): string {
  if (tile.family === "terminal" && stage === "connector") return "Add Demarly and sign in";
  if (stage === "connector") return `Add Demarly in ${tile.where}`;
  if (stage === "message") return tile.family === "vps" ? "Send one message to your agent" : "Send the setup message";
  return "Connected";
}

function B({ children }: { children: ReactNode }) {
  return <strong className="font-semibold text-foreground">{children}</strong>;
}

// ---- clipboard --------------------------------------------------------------------------------

/** Copies text, including text that is still being fetched (kept inside the click's activation). */
async function copyText(text: string | Promise<string>): Promise<void> {
  if (typeof text !== "string" && typeof ClipboardItem !== "undefined" && navigator.clipboard?.write) {
    try {
      await navigator.clipboard.write([new ClipboardItem({ "text/plain": text.then((t) => new Blob([t], { type: "text/plain" })) })]);
      return;
    } catch {
      // Fall through: some browsers reject promised items.
    }
  }
  await navigator.clipboard.writeText(await text);
}

// ---- panel ------------------------------------------------------------------------------------

export interface PanelProps {
  tile: Tile;
  attempt: ConnectAttempt | null;
  view: PanelView;
  acted: Acted;
  creating: boolean;
  createError: string | null;
  now: number;
  onActed: (patch: Acted) => void;
  onStartAgain: () => void;
  onReconnect: () => void;
  onRetryConsent: () => void;
  onRetryCreate: () => void;
  onNewCode: () => Promise<void>;
  onAttempt: (a: ConnectAttempt) => void;
  onCancel: () => Promise<void>;
}

export function ConnectPanel(props: PanelProps) {
  const { tile, attempt, view, creating, createError, now } = props;
  const headingId = useId();
  const left = minutesLeft(attempt, now);
  const registered = view.registered;
  const [cancelling, setCancelling] = useState(false);
  const canCancel = !!attempt && !registered && ["waiting", "authorized", "checking_tools"].includes(attempt.phase);

  return (
    <section aria-labelledby={headingId} className="flex min-w-0 flex-col gap-5 rounded-xl border border-rule bg-surface p-4 shadow-sm sm:p-6">
      <header className="grid grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-x-3 gap-y-2">
        <AgentLogo product={tile.product} size={44} />
        <div className="contents">
          <h2 id={headingId} className="col-start-2 row-start-1 flex flex-wrap items-center gap-2 font-display text-section">
            {tile.name}
            {tile.experimental ? <Badge variant="attention">Experimental</Badge> : null}
          </h2>
          {tile.product !== "grok_bot" || !registered ? (
            <p className="col-span-full row-start-2 text-small text-muted-foreground">
              {tile.family === "vps"
                ? "Your agent sets itself up from one message. You approve anything it needs."
                : tile.family === "terminal"
                ? "Checks for work when you ask. No background process required."
                : `You add Demarly in ${tile.where}, then send one message. This page follows along.`}
            </p>
          ) : null}
        </div>
        {canCancel ? (
          <Button
            variant="ghost"
            size="sm"
            className="col-start-3 row-start-1 px-1 sm:px-3"
            pending={cancelling}
            onClick={async () => {
              setCancelling(true);
              try {
                await props.onCancel();
              } finally {
                setCancelling(false);
              }
            }}
          >
            Cancel setup
          </Button>
        ) : null}
      </header>

      {createError ? (
        <Notice tone="danger" live title="Could not start the setup" action={<Button variant="primary" size="sm" onClick={props.onRetryCreate}>Try again</Button>}>
          {createError}
        </Notice>
      ) : null}

      {!attempt && !createError ? <PanelSkeleton creating={creating} /> : null}

      {attempt ? (
        <>
          <ol className="flex flex-col gap-3">
            {stagesFor(tile).map((stage, i) => (
              <StageCard key={stage} n={i + 1} title={stageTitle(tile, stage)} state={stageState(stagesFor(tile), stage, view.stage, attempt)}>
                {stage === view.stage ? <StageBody {...props} stage={stage} attempt={attempt} /> : null}
              </StageCard>
            ))}
          </ol>

          <Progress attempt={attempt} minutes={left} />
          {view.stage !== "finish" && !view.failure ? <ReviewAccess linkId={attempt.link_id} /> : null}
        </>
      ) : null}
    </section>
  );
}

function stageState(stages: Stage[], stage: Stage, current: Stage, a: ConnectAttempt): "done" | "current" | "todo" {
  if (stage === "finish" && a.phase === "connected") return "done";
  const i = stages.indexOf(stage);
  const at = stages.indexOf(current);
  return i < at ? "done" : i === at ? "current" : "todo";
}

function PanelSkeleton({ creating }: { creating: boolean }) {
  return (
    <div className="flex flex-col gap-3" aria-busy="true">
      <div className="h-28 rounded-lg skeleton-pulse bg-surface-muted" />
      <div className="h-12 rounded-lg skeleton-pulse bg-surface-muted" />
      <p role="status" className="text-small text-muted-foreground">
        {creating ? "Making a private link for this agent…" : "Loading…"}
      </p>
    </div>
  );
}

function StageCard({ n, title, state, children }: { n: number; title: string; state: "done" | "current" | "todo"; children?: ReactNode }) {
  return (
    <li
      aria-current={state === "current" ? "step" : undefined}
      className={cn(
        "rounded-lg border px-4 py-3",
        state === "current" ? "border-rule-strong bg-raised" : "border-rule bg-surface",
      )}
    >
      <div className="flex items-center gap-3">
        <span
          aria-hidden="true"
          className={cn(
            "flex size-6 shrink-0 items-center justify-center rounded-full text-caption font-semibold tabular",
            state === "done" ? "bg-success-soft text-success" : state === "current" ? "bg-primary text-primary-foreground" : "border border-rule-strong text-muted-foreground",
          )}
        >
          {state === "done" ? <Check className="size-3.5" /> : n}
        </span>
        <h3 className={cn("text-small font-semibold", state === "todo" && "text-muted-foreground")}>{title}</h3>
        <span className="sr-only">{state === "done" ? "(done)" : state === "current" ? "(current step)" : "(next)"}</span>
      </div>
      {children ? <div className="mt-3 sm:pl-9">{children}</div> : null}
    </li>
  );
}

function StepList({ items }: { items: ReactNode[] }) {
  if (items.length === 0) return null;
  return (
    <ol className="flex list-decimal flex-col gap-1.5 pl-4 text-small text-muted-foreground marker:text-subtle-foreground">
      {items.map((item, i) => (
        <li key={i} className="pl-1">{item}</li>
      ))}
    </ol>
  );
}

function StageBody(props: PanelProps & { stage: Stage; attempt: ConnectAttempt }) {
  const { tile, attempt, view, stage } = props;
  if (view.failure) return <FailureBody {...props} />;
  if (stage === "finish") return <FinishBody {...props} />;

  const grokSetupLink = tile.product === "grok_bot" && stage === "message" ? grokPromptLink(attempt.setup_message) : null;
  const steps = stage === "message" ? messageSteps(tile, grokSetupLink !== null)
    : tile.family === "terminal"
      ? [attempt.setup_steps, <>Review the access request in your browser and choose <B>Allow</B>.</>]
      : connectorSteps(tile);
  return (
    <div className="flex flex-col gap-4">
      {tile.family === "vps" ? (
        <Notice tone="attention" title="Paste this in a private chat with your agent">
          It carries a private one-time code for your workspace. Never paste it in a shared channel or group.
        </Notice>
      ) : null}
      {stage === "connector" && view.primary === "copy_url" ? <UrlPreview url={attempt.mcp_url} /> : null}
      {view.primary === "copy_command" ? (
        <div className="min-w-0 rounded-md border border-rule bg-surface-muted px-3 py-3">
          <p className="mb-1 text-caption text-muted-foreground">Run in your terminal</p>
          <code className="block select-all font-mono text-small [overflow-wrap:anywhere]">{attempt.terminal_commands?.add}</code>
        </div>
      ) : null}
      <StepList items={steps} />
      <ActionRow {...props} />
      {stage === "connector" && attempt.terminal_commands ? (
        <details className="text-small text-muted-foreground">
          <summary className="cursor-pointer">Connecting over SSH?</summary>
          <p className="mt-2">
            {tile.product === "hermes_cli"
              ? "Use an interactive terminal first. To sign in again, run the command below."
              : "If sign-in doesn’t open on this computer, run this in the same terminal."}
          </p>
          <code className="my-2 block select-all font-mono text-foreground [overflow-wrap:anywhere]">{attempt.terminal_commands.login}</code>
          Open the sign-in link in your browser. If prompted, paste the full redirect URL back into the terminal within 90 seconds. Keep it private.
        </details>
      ) : null}
    </div>
  );
}

function UrlPreview({ url }: { url: string }) {
  return (
    <div className="min-w-0 rounded-sm border border-rule bg-surface-muted px-3 py-2">
      <p className="text-caption text-subtle-foreground">Connector URL</p>
      <p className="truncate font-mono text-small" title={url}>{url}</p>
    </div>
  );
}

/** The single primary action for the current stage, its confirmation, and any quiet alternative. */
function ActionRow(props: PanelProps & { stage: Stage; attempt: ConnectAttempt }) {
  const { tile, attempt, view, stage, onActed } = props;
  const [state, setState] = useState<"idle" | "busy" | "done">("idle");
  const [error, setError] = useState<string | null>(null);
  const secret = useRef<string | null>(null);
  const primary = view.primary as PrimaryAction | null;

  useEffect(() => {
    if (state !== "done") return;
    const t = setTimeout(() => setState("idle"), 2000);
    return () => clearTimeout(t);
  }, [state]);

  if (!primary) return null;

  const mark = () => onActed(stage === "connector" ? { connector: true } : { message: true });

  const vpsText = async (): Promise<string> => {
    // Newer APIs put a one-time pairing code in the owner's setup message: copy it as it is.
    if (attempt.pairing_expires_at) return attempt.setup_message;
    if (!secret.current) {
      const minted = await agentsApi.mintToken(attempt.link_id, { name: `${tile.name} setup`, ttl_days: null });
      secret.current = minted.secret;
    }
    return vpsMessage(attempt.setup_message, secret.current);
  };

  const grokText = stage === "connector" ? grokConnectorPrompt(attempt.mcp_url) : attempt.setup_message;
  const grokHref = primary === "open_grok" ? grokPromptLink(grokText) : null;

  const run = async () => {
    setError(null);
    setState("busy");
    try {
      if (primary === "copy_url") await copyText(attempt.mcp_url);
      else if (primary === "copy_command" && attempt.terminal_commands?.add) await copyText(attempt.terminal_commands.add);
      else if (primary === "copy_connector_message") await copyText(museConnectorMessage(attempt));
      else if (primary === "copy_message") await copyText(attempt.setup_message);
      else if (primary === "copy_vps_message") await copyText(attempt.pairing_expires_at ? attempt.setup_message : vpsText());
      else if (primary === "open_grok" && grokHref) window.location.href = grokHref;
      mark();
      setState("done");
    } catch (err) {
      setState("idle");
      setError(primary === "copy_vps_message" ? actionMessage(err) : "Copy did not work in this browser. Select the text and copy it by hand.");
    }
  };

  const done = state === "done";
  const label = done ? (primary === "open_grok" ? "Opened" : "Copied") : PRIMARY_LABEL[primary];
  const waiting = view.waiting;

  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <Button variant={waiting ? "secondary" : "primary"} onClick={run} pending={state === "busy"}>
          {done ? <Check aria-hidden="true" /> : primary === "open_grok" ? <ExternalLink aria-hidden="true" /> : null}
          {waiting && !done ? (primary === "open_grok" ? "Open again" : "Copy again") : label}
        </Button>
        {primary === "open_grok" ? (
          <Button
            variant="link"
            size="sm"
            className="h-auto whitespace-normal text-left"
            onClick={async () => {
              try {
                await copyText(grokText);
                mark();
                setState("done");
              } catch {
                setError("Copy did not work in this browser.");
              }
            }}
          >
            No Grok app here? Copy the message
          </Button>
        ) : null}
      </div>
      <p role="status" className="text-caption text-muted-foreground">
        {done && primary !== "open_grok" ? "Copied. " : ""}
        {waiting ? <span className="inline-flex items-center gap-1.5"><WorkingDots /> Waiting for your agent…</span> : null}
      </p>
      {error ? <p role="alert" className="text-caption font-medium text-danger">{error}</p> : null}
      {error && primary === "copy_message" ? (
        <pre className="select-all whitespace-pre-wrap font-mono text-small [overflow-wrap:anywhere]">{attempt.setup_message}</pre>
      ) : null}
    </div>
  );
}

// ---- failure and finish -----------------------------------------------------------------------

function FailureBody(props: PanelProps & { attempt: ConnectAttempt }) {
  const { view } = props;
  const failure = view.failure!;
  return (
    <div className="flex flex-col gap-4">
      <Notice tone="danger" live title={failure.title}>{failure.body}</Notice>
      {props.attempt.terminal_commands && failure.retry === "start_again" ? (
        <p className="text-small text-muted-foreground">
          If you added this connection, remove the old entry in the same terminal before starting again.
          <code className="mt-1 block select-all font-mono text-foreground [overflow-wrap:anywhere]">{props.attempt.terminal_commands.remove}</code>
        </p>
      ) : null}
      <RetryRow {...props} />
    </div>
  );
}

function RetryRow(props: PanelProps & { attempt: ConnectAttempt }) {
  const failure = props.view.failure!;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const go = async () => {
    setBusy(true);
    setError(null);
    try {
      if (failure.retry === "new_code") await props.onNewCode();
      else if (failure.retry === "start_again") props.onStartAgain();
      else if (failure.retry === "reconnect") props.onReconnect();
      else props.onRetryConsent();
    } catch (err) {
      setError(actionMessage(err));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-3">
        <Button variant="primary" onClick={go} pending={busy}>{PRIMARY_LABEL[failure.retry]}</Button>
        {failure.kind === "check" && props.attempt.agent_id ? (
          <Button variant="secondary" render={<Link href={`/agents/${props.attempt.agent_id}`} />} nativeButton={false}>View agent</Button>
        ) : null}
      </div>
      {error ? <p role="alert" className="text-caption font-medium text-danger">{error}</p> : null}
    </div>
  );
}

function FinishBody(props: PanelProps & { attempt: ConnectAttempt }) {
  const { tile, attempt } = props;
  const { data: agent } = useAgent(attempt.agent_id);
  const grok = tile.product === "grok_bot";
  const scheduled = grok && attempt.delivery_mode === "checks_on_schedule";
  const delivery = scheduled
    ? { label: attempt.delivery_label, verified: Boolean(attempt.delivery_verified_at) }
    : deliveryLabel(attempt.delivery_mode, attempt.delivery_label);
  return (
    <div className="flex flex-col gap-4">
      {attempt.phase === "connected" || scheduled ? (
        <p className="flex flex-wrap items-center gap-2 text-small">
          <StatusPill status="ready" label="Connected" />
          <span className={cn("inline-flex items-center gap-1.5", delivery.verified ? "text-foreground" : "text-muted-foreground")}>
            {delivery.verified ? <Check className="size-3.5 text-success" aria-hidden="true" /> : <Circle className="size-3 text-subtle-foreground" aria-hidden="true" />}
            {delivery.label}
          </span>
        </p>
      ) : null}
      {attempt.phase === "testing_wake" ? (
        <p role="status" className="inline-flex items-center gap-2 text-small text-muted-foreground"><WorkingDots /> Testing wake. Demarly sent a harmless test and is waiting for the agent to answer.</p>
      ) : null}
      {agent ? <MapCardPreview agent={agent} /> : attempt.agent_id ? <div className="h-[106px] w-full max-w-[242px] rounded-lg skeleton-pulse bg-surface-muted" /> : null}
      {attempt.phase === "connected" && !delivery.verified && !grok ? (
        <p className="text-small text-muted-foreground">
          {tile.name} picks up handoffs when you ask it to check Demarly. Demarly shows how it hears about work once a test proves it.
        </p>
      ) : null}
      {scheduled && !delivery.verified ? (
        <p role="status" className="text-small text-muted-foreground">Waiting for your Bot’s first scheduled check.</p>
      ) : null}
      {grok && attempt.phase === "connected" && ["routine_rejected", "delivery_check_expired"].includes(attempt.error_code ?? "") ? (
        <p role="status" className="text-small text-muted-foreground">Demarly couldn’t confirm instant wake.</p>
      ) : null}
      {grok && attempt.phase === "connected" && attempt.delivery_mode !== "wakes_on_handoff" ? (
        <>
          {!scheduled && attempt.delivery_mode !== "wakes_via_browser" ? <GrokAutomaticChecking attempt={attempt} /> : null}
          <details className="text-small">
            <summary className="cursor-pointer text-muted-foreground">Advanced</summary>
            <div className="mt-2"><GrokWake attempt={attempt} onAttempt={props.onAttempt} /></div>
          </details>
        </>
      ) : null}
      <div className="flex flex-wrap items-center gap-3">
        {attempt.agent_id ? (
          <Button variant="primary" render={<Link href={`/agents/${attempt.agent_id}`} />} nativeButton={false}>
            View agent
          </Button>
        ) : null}
        <Button variant="ghost" onClick={props.onStartAgain}>Connect another</Button>
      </div>
    </div>
  );
}

/** The card exactly as it now sits on the agent map. */
function MapCardPreview({ agent }: { agent: Agent }) {
  const product = products[resolveProduct(agent)].label;
  return (
    <div className="flex flex-col gap-1.5">
      <p className="text-caption text-subtle-foreground">On your agent map</p>
      <Link href={`/agents/${agent.id}`} className="map-agent-card !cursor-pointer" style={{ width: "100%", maxWidth: 242, minHeight: 106 }} aria-label={`${agent.name}, ${product}. Open details.`}>
        <span className="flex w-full min-w-0 items-center gap-3">
          <AgentLogo {...agent} size={38} />
          <span className="min-w-0 flex-1">
            <span className="map-agent-name block truncate">{agent.name}</span>
            <span className="block truncate text-small text-muted-foreground">{agent.title || product}</span>
          </span>
        </span>
        <span className="map-agent-footer">
          <StatusPill status={agent.status} />
          <span className="truncate text-caption text-subtle-foreground">{product} · {WHERE_SHORT[agent.where]}</span>
        </span>
      </Link>
    </div>
  );
}

function GrokAutomaticChecking({ attempt }: { attempt: ConnectAttempt }) {
  const [copyState, setCopyState] = useState<"idle" | "copied" | "error">("idle");
  return (
    <details className="rounded-sm border border-rule px-3 py-2 text-small">
      <summary className="cursor-pointer font-semibold">Set up automatic checking</summary>
      <div className="mt-3 flex flex-col gap-2">
        <p>Paste this message into the same Bot chat and send it. Each 10-minute check uses a Grok run.</p>
        <p className="whitespace-pre-wrap break-words rounded-sm bg-surface-muted p-2 text-caption">{attempt.setup_message}</p>
        <Button variant="secondary" size="sm" className="self-start" onClick={async () => {
          try {
            await copyText(attempt.setup_message);
            setCopyState("copied");
          } catch {
            setCopyState("error");
          }
        }}>Copy setup message</Button>
        {copyState === "copied" ? <span role="status">Copied</span> : null}
        {copyState === "error" ? <span role="alert">Select the message above and copy it by hand.</span> : null}
      </div>
    </details>
  );
}

/** Optional manual setup for an existing Grok routine. */
function GrokWake({ attempt, onAttempt }: { attempt: ConnectAttempt; onAttempt: (a: ConnectAttempt) => void }) {
  const [url, setUrl] = useState("");
  const [key, setKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const urlOk = /^https:\/\/\S+$/i.test(url.trim()) || /^http:\/\/(localhost|127\.0\.0\.1)(:\d+)?\//i.test(url.trim());
  const ready = urlOk && key.trim().length > 0;

  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      const next = await agentsApi.testWake(attempt.id, { url: url.trim(), key: key.trim() });
      setKey("");
      setSaved(true);
      onAttempt(next);
    } catch (err) {
      setError(actionMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form
      className="flex flex-col gap-3 rounded-lg border border-rule bg-surface p-4"
      onSubmit={(e) => {
        e.preventDefault();
        if (ready && !busy) void save();
      }}
    >
      <div>
        <h4 className="text-small font-semibold">Let Demarly wake your Bot</h4>
        <ol className="mt-1 flex list-decimal flex-col gap-1 pl-4 text-small text-muted-foreground">
          <li className="pl-1">Open the routine your Bot saved, then its <B>Webhook</B> section.</li>
          <li className="pl-1">Copy <B>POST to</B> (<B>URL</B> on mobile) and <B>Key</B> into these fields, then choose <B>Save and test</B>.</li>
        </ol>
      </div>
      <FormField label="POST to" hint="The routine's webhook address.">
        <Input type="url" inputMode="url" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://" autoComplete="off" spellCheck={false} />
      </FormField>
      <FormField label="Key" hint="Stored encrypted. Never shown again.">
        <Input type="password" value={key} onChange={(e) => setKey(e.target.value)} autoComplete="new-password" spellCheck={false} />
      </FormField>
      {error ? <p role="alert" className="text-caption font-medium text-danger">{error}</p> : null}
      {saved ? <p role="status" className="text-caption text-muted-foreground">Saved. Demarly sent a test; the result shows above as soon as your Bot answers.</p> : null}
      <div>
        <Button type="submit" variant="secondary" pending={busy} disabled={!ready}>Save and test</Button>
      </div>
    </form>
  );
}

// ---- progress and access ----------------------------------------------------------------------

function Progress({ attempt, minutes }: { attempt: ConnectAttempt; minutes: number | null }) {
  const items = progressItems(attempt);
  const failed = attempt.phase === "failed" || attempt.phase === "expired";
  return (
    <div className="flex flex-col gap-2 rounded-lg border border-rule bg-surface-muted px-4 py-3">
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-caption font-semibold text-muted-foreground">Live status</h3>
        {minutes !== null ? <span className="text-caption text-subtle-foreground tabular">Link expires in {minutes} min</span> : null}
      </div>
      <ol aria-live="polite" className="flex flex-col gap-1.5 sm:flex-row sm:flex-wrap sm:gap-x-5">
        {items.map((it) => (
          <li key={it.phase} className={cn("inline-flex items-center gap-2 text-small", it.state === "todo" ? "text-subtle-foreground" : "text-foreground")}>
            {it.state === "done" ? (
              <Check className="size-3.5 text-success" aria-hidden="true" />
            ) : it.state === "current" ? (
              <WorkingDots />
            ) : (
              <Circle className="size-3" aria-hidden="true" />
            )}
            <span className={cn(it.state === "current" && "font-medium")}>{it.label}</span>
            <span className="sr-only">{it.state === "done" ? "(done)" : it.state === "current" ? "(now)" : "(not yet)"}</span>
          </li>
        ))}
        {failed ? (
          <li className="inline-flex items-center gap-2 text-small font-medium text-danger">
            <CircleAlert className="size-3.5" aria-hidden="true" />
            {attempt.phase === "expired" ? "Expired" : "Stopped"}
          </li>
        ) : null}
      </ol>
    </div>
  );
}

const OPTIONAL_SCOPES: Scope[] = ["kb:read", "kb:write", "connectors:read", "connectors:write"];

function ReviewAccess({ linkId }: { linkId: string }) {
  const [open, setOpen] = useState(false);
  const { data: link, mutate } = useLink(open ? linkId : null);
  const [draft, setDraft] = useState<Scope[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const panelId = useId();
  const current = draft ?? link?.scopes ?? [];
  const dirty = draft !== null && link !== undefined && [...draft].sort().join() !== [...link.scopes].sort().join();

  const toggle = (s: Scope) => {
    setSaved(false);
    setDraft(current.includes(s) ? current.filter((x) => x !== s) : [...current, s]);
  };

  const save = async () => {
    if (!draft) return;
    setBusy(true);
    setError(null);
    try {
      await agentsApi.updateLink(linkId, { scopes: draft });
      await mutate();
      setDraft(null);
      setSaved(true);
    } catch (err) {
      setError(actionMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex flex-col gap-3">
      <p className="text-small text-muted-foreground">{DEFAULT_ACCESS_COPY}</p>
      <Button variant="ghost" size="sm" className="self-start" aria-expanded={open} aria-controls={panelId} onClick={() => setOpen((o) => !o)}>
        Review access
        <ChevronDown aria-hidden="true" className={cn("transition-transform", open && "rotate-180")} />
      </Button>
      {open ? (
        <fieldset id={panelId} className="flex flex-col gap-1 rounded-lg border border-rule p-4">
          <legend className="px-1 text-small font-semibold">What this agent may use</legend>
          <p className="mb-2 text-caption text-muted-foreground">
            Every assistant on the same account shares this access.
          </p>
          <label className="flex min-h-10 items-start gap-3 py-1.5">
            <Checkbox checked={current.includes("handoffs:work")} disabled className="mt-0.5" />
            <span>
              <span className="block text-small font-medium">{SCOPE_COPY["handoffs:work"].label}</span>
              <span className="block text-caption text-muted-foreground">{SCOPE_COPY["handoffs:work"].explain}</span>
            </span>
          </label>
          {OPTIONAL_SCOPES.map((s) => (
            <label key={s} className="flex min-h-10 items-start gap-3 py-1.5">
              <Checkbox checked={current.includes(s)} onCheckedChange={() => toggle(s)} disabled={!link} className="mt-0.5" />
              <span>
                <span className="block text-small font-medium">{SCOPE_COPY[s].label}</span>
                <span className="block text-caption text-muted-foreground">{SCOPE_COPY[s].explain}</span>
              </span>
            </label>
          ))}
          {error ? <p role="alert" className="text-caption font-medium text-danger">{error}</p> : null}
          <div className="mt-2 flex items-center gap-3">
            <Button variant="secondary" size="sm" disabled={!dirty} pending={busy} onClick={save}>Save access</Button>
            {saved ? <span role="status" className="text-caption text-muted-foreground">Saved</span> : null}
          </div>
        </fieldset>
      ) : null}
    </div>
  );
}
