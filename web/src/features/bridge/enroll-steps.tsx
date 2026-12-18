"use client";
// The "Claude Code or Codex on this computer" path of the connect wizard (/agents/new):
// name the computer, run the bridge with a one-time code, then see the agents it found.
import { Check } from "lucide-react";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { CodeBlock } from "@/components/ui/code-block";
import { CopyButton } from "@/components/ui/copy-button";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Notice } from "@/components/ui/notice";
import { SectionSlug } from "@/components/ui/section-slug";
import { Working } from "@/components/ui/working";
import { API_BASE_URL, isApiError } from "@/lib/api";

import { AgentLogo } from "@/features/agents/agent-logo";
import { actionMessage } from "@/features/agents/error-notice";
import { useAgents } from "@/features/agents/hooks";
import { canContinue } from "@/features/agents/wizard/reducer";
import { StepFooter, type StepProps } from "@/features/agents/wizard/step-parts";

import { bridgeApi } from "./api";
import { BridgeStatePill, HarnessList } from "./bridge-status";
import { useBridgeLinks, useNow, useRefreshBridge } from "./hooks";
import { BRIDGE_LABEL_MAX, codeDeadline, enrollCommands, enrollView, formatCountdown, secondsLeft, apiOrigin } from "./logic";

/** Both product logos, for the choice card title. */
export function BridgeKindLogos({ size = 30, overlap = false }: { size?: number; overlap?: boolean }) {
  return (
    <span className={overlap ? "flex shrink-0 items-center [&>*+*]:-ml-2.5 [&>*+*]:ring-2 [&>*+*]:ring-surface" : "flex shrink-0 items-center gap-1.5"}>
      <AgentLogo product="claude_code" size={size} />
      <AgentLogo product="codex" size={size} />
    </span>
  );
}

/** Create a bridge link and hand its code to the wizard. Shared by "Make a code" and "Make a new code". */
function useIssueCode({ state, dispatch }: StepProps) {
  const refresh = useRefreshBridge();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const issue = async (replace?: string) => {
    setBusy(true);
    setError(null);
    try {
      if (replace) {
        // The old code can no longer be used; remove its pending link so it does not linger.
        await bridgeApi.revokeLink(replace).catch((err) => {
          if (!isApiError(err) || err.status !== 404) throw err;
        });
      }
      const res = await bridgeApi.createLink(state.label.trim());
      dispatch({ type: "bridge_code", link: res.link, code: res.code, deadline: codeDeadline(res.code_expires_at, Date.now()) });
      void refresh();
    } catch (err) {
      setError(actionMessage(err));
    } finally {
      setBusy(false);
    }
  };
  return { issue, busy, error };
}

// ---- step 2: name the computer ------------------------------------------------------------------

export function StepBridgeName(props: StepProps) {
  const { state, dispatch } = props;
  const { issue, busy, error } = useIssueCode(props);
  const tooLong = state.label.trim().length > BRIDGE_LABEL_MAX;
  return (
    <section aria-labelledby="bridge-name" className="flex flex-col gap-6">
      <div>
        <h2 id="bridge-name" className="font-display text-section">Name this computer</h2>
        <p className="mt-1 text-small text-muted-foreground">
          The Demarly Bridge is a small program that runs here. It connects out to Demarly and runs the Claude Code or Codex CLI you already have installed and signed in. Your provider login stays on this computer.
        </p>
      </div>

      <form
        className="flex flex-col gap-6"
        onSubmit={(e) => {
          e.preventDefault();
          if (canContinue(state) && !busy) void issue();
        }}
      >
        <FormField label="Label" hint="How this computer appears in Settings and on the map." error={tooLong ? `Keep it under ${BRIDGE_LABEL_MAX} characters.` : undefined} required>
          <Input value={state.label} onChange={(e) => dispatch({ type: "patch", patch: { label: e.target.value } })} autoComplete="off" />
        </FormField>

        <Notice title="What you need">
          Node.js 24, the Demarly folder on this computer, and Claude Code or Codex installed and signed in. The next step gives you a one-time code and the commands to run.
        </Notice>

        {error ? <Notice tone="danger" live title="Could not make a code">{error}</Notice> : null}
        <StepFooter>
          <Button type="button" variant="secondary" onClick={() => dispatch({ type: "back" })} disabled={busy}>
            Back
          </Button>
          <Button type="submit" variant="primary" pending={busy} disabled={!canContinue(state)}>
            Make a code
          </Button>
        </StepFooter>
      </form>
    </section>
  );
}

// ---- step 3: run the bridge and wait --------------------------------------------------------------

export function StepBridgeRun(props: StepProps) {
  const { state, dispatch } = props;
  const { link, code, deadline, present } = state.bridge;
  const refresh = useRefreshBridge();
  const { issue, busy, error } = useIssueCode(props);
  const { data, error: pollError } = useBridgeLinks(2000);
  const misses = useRef(0);
  const linkId = link?.id;

  // Feed each poll to the reducer. A link missing twice in a row is treated as gone, so a poll
  // that started before the code was made cannot flash "revoked".
  useEffect(() => {
    if (!data || !linkId) return;
    const fresh = data.links.find((l) => l.id === linkId) ?? null;
    if (fresh) {
      misses.current = 0;
      dispatch({ type: "bridge_update", link: fresh });
    } else if (++misses.current >= 2) {
      dispatch({ type: "bridge_update", link: null });
    }
  }, [data, linkId, dispatch]);

  // Tick every second only while a code is waiting to be used.
  const now = useNow(1000, present && !!link && !link.enrolled_at && link.status === "pending");
  const view = enrollView(present ? link : null, deadline, now);
  const left = deadline !== null ? secondsLeft(deadline, now) : 0;
  const origin = apiOrigin(API_BASE_URL, typeof window === "undefined" ? "" : window.location.origin);
  const [leaving, setLeaving] = useState(false);

  if (!link || !code) return null;
  const enrolled = !!link.enrolled_at;
  const commands = enrollCommands(origin, code);

  const cancel = async () => {
    setLeaving(true);
    if (!enrolled && view !== "revoked") {
      // An unused code is withdrawn rather than left working for the rest of its ten minutes.
      await bridgeApi.revokeLink(link.id).catch(() => undefined);
      void refresh();
    }
  };

  return (
    <section aria-labelledby="bridge-run" className="flex flex-col gap-6">
      <div>
        <h2 id="bridge-run" className="font-display text-section">Run the bridge on {link.label}</h2>
        <p className="mt-1 text-small text-muted-foreground">
          Open PowerShell or Git Bash in the Demarly folder and run these in order. Leave the last one running: the agents can take handoffs only while it runs.
        </p>
      </div>

      {view === "revoked" ? (
        <Notice
          tone="danger"
          live
          title="This link was revoked"
          action={
            <Button variant="primary" size="sm" onClick={() => dispatch({ type: "bridge_restart" })}>
              Start again
            </Button>
          }
        >
          The code and anything enrolled with it no longer work. Start again to make a new code.
        </Notice>
      ) : view === "expired" ? (
        <Notice
          tone="attention"
          live
          title="This code expired"
          action={
            <Button variant="primary" size="sm" pending={busy} onClick={() => void issue(link.id)}>
              Make a new code
            </Button>
          }
        >
          Codes last 10 minutes and this one was not used in time. A new code replaces it.
        </Notice>
      ) : enrolled ? (
        <p className="flex items-center gap-2 text-small">
          <Check className="size-4 text-success" aria-hidden="true" />
          Enrolled. The one-time code is used up and this computer now has its own credential.
        </p>
      ) : (
        <div className="flex flex-col gap-2">
          <CodeBlock label="One-time code (shown once)" code={code} />
          <p className="text-small text-muted-foreground">
            <span role="timer" aria-live="off" className="tabular text-foreground">
              Expires in {formatCountdown(left)}
            </span>
            . It works once. If it runs out, you can make a new one here.
          </p>
        </div>
      )}
      {error ? <Notice tone="danger" live title="Could not make a new code">{error}</Notice> : null}

      {view !== "revoked" && view !== "expired" ? (
        <div className="flex flex-col gap-3">
          <SectionSlug>Commands</SectionSlug>
          <ol className="flex flex-col gap-2">
            {commands.map((c, i) => {
              const done = enrolled && i < 3;
              return (
                <li key={c.label} className="flex flex-col gap-1.5 rounded-lg border border-rule bg-surface p-3 shadow-xs">
                  <span className="flex items-center gap-2 text-caption font-medium text-muted-foreground">
                    <span className="tabular">{i + 1}.</span> {c.label}
                    {done ? (
                      <span className="inline-flex items-center gap-1 text-success">
                        <Check className="size-3.5" aria-hidden="true" /> Done
                      </span>
                    ) : null}
                  </span>
                  <span className="flex items-center gap-2 rounded-sm bg-surface-muted py-1 pr-1 pl-3">
                    <code className="min-w-0 flex-1 overflow-x-auto py-1 font-mono text-small whitespace-pre text-foreground">{c.command}</code>
                    <CopyButton value={c.command} iconOnly label={`Copy: ${c.label}`} />
                  </span>
                </li>
              );
            })}
          </ol>
          <p className="text-caption text-muted-foreground">
            In PowerShell, <code className="text-foreground">npm.cmd</code> works even when the execution policy blocks <code className="text-foreground">npm</code>. In Git Bash, plain <code className="text-foreground">npm</code> works too.
          </p>
        </div>
      ) : null}

      <div aria-live="polite" className="flex flex-col gap-3">
        {view === "waiting_code" ? (
          <Working label="Waiting for the bridge to enroll" />
        ) : view === "waiting_start" ? (
          <div className="flex flex-col gap-2">
            <Working label="Waiting for the bridge to start" />
            <p className="text-small text-muted-foreground">Run the last command. The bridge connects within a few seconds of starting.</p>
          </div>
        ) : view === "no_harness" ? (
          <Notice tone="attention" title="Connected, but no Claude Code or Codex found">
            The bridge is running but found neither CLI on this computer. Install Claude Code or Codex, sign in, then stop the bridge with Ctrl+C and start it again. It looks for them when it starts.
          </Notice>
        ) : null}
        {pollError && !data ? <p className="text-small text-muted-foreground">Cannot reach the API to check the bridge. Still trying.</p> : null}
      </div>

      <StepFooter>
        <Button variant="secondary" render={<Link href="/agents" onClick={() => void cancel()} />} nativeButton={false} disabled={leaving}>
          {enrolled || view === "revoked" ? "Finish later" : "Cancel"}
        </Button>
        {link ? (
          <span className="inline-flex items-center gap-2 text-caption text-muted-foreground">
            <BridgeStatePill link={link} variant="plain" />
          </span>
        ) : null}
      </StepFooter>
    </section>
  );
}

// ---- step 4: done ---------------------------------------------------------------------------------

export function StepBridgeDone({ state }: StepProps) {
  const { link: initial } = state.bridge;
  const { data } = useBridgeLinks(5000);
  const { data: agents } = useAgents();
  const link = data?.links.find((l) => l.id === initial?.id) ?? initial;
  if (!link) return null;
  const n = link.harnesses.length;
  return (
    <section aria-labelledby="bridge-done" className="flex flex-col gap-6">
      <div>
        <h2 id="bridge-done" className="font-display text-section">{link.label} is connected</h2>
        <p className="mt-1 text-small text-muted-foreground">
          The bridge found {n === 1 ? "one agent" : `${n} agents`} on this computer. {n === 1 ? "It is" : "They are"} on the map now, reporting to Demarly.
        </p>
      </div>

      <div className="flex flex-wrap items-center gap-3">
        <BridgeStatePill link={link} />
      </div>

      <HarnessList harnesses={link.harnesses} agents={agents} />

      <Notice title="Keep the bridge running">
        Handoffs reach these agents only while the bridge runs on {link.label}. Stop it with Ctrl+C; start it again with <code>npm.cmd start -- start</code> from the bridge folder. Every write to your apps still waits for your approval.
      </Notice>

      <StepFooter>
        <Button variant="primary" render={<Link href="/agents" />} nativeButton={false}>
          Open the map
        </Button>
        <Button variant="secondary" render={<Link href="/settings" />} nativeButton={false}>
          Manage in Settings
        </Button>
      </StepFooter>
    </section>
  );
}
