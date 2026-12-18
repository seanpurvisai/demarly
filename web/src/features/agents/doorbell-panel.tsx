"use client";

import { Bell, Check, TriangleAlert } from "lucide-react";
import { useState } from "react";
import useSWR from "swr";

import { Button } from "@/components/ui/button";
import { Notice } from "@/components/ui/notice";
import { SectionSlug } from "@/components/ui/section-slug";
import { api, isApiError } from "@/lib/api";

import { actionMessage } from "./error-notice";

type DoorbellStatus = {
  status: "disconnected" | "saved" | "needs_attention";
  hosted_target?: "muse" | "grok_bot";
  enabled?: boolean;
};

type SignIn = { id: string; live_view_url: string; expires_at: string };
type Action = "start" | "save" | "cancel" | "test" | "disconnect";

export function DoorbellPanel({ agentId, onChange }: { agentId: string; onChange: () => void }) {
  const path = `/doorbell/${agentId}`;
  const { data: status, mutate } = useSWR(path, () => api.get<DoorbellStatus>(path));
  const [signIn, setSignIn] = useState<SignIn | null>(null);
  const [pending, setPending] = useState<Action | null>(null);
  const [error, setError] = useState<string | null>(null);

  if (!status?.hosted_target) return null;
  const target = status.hosted_target === "muse" ? "Muse" : "Grok Bot";
  const needsAttention = status.status === "needs_attention";

  async function run(action: Action, perform: () => Promise<void>) {
    setPending(action);
    setError(null);
    try {
      await perform();
    } catch (err) {
      setError(actionMessage(err));
      if ((action === "cancel" || action === "save") && isApiError(err) && err.status === 404) setSignIn(null);
    } finally {
      await mutate().catch(() => undefined);
      onChange();
      setPending(null);
    }
  }

  return (
    <section className="flex flex-col gap-3 border-t border-rule pt-6" aria-label="Browser doorbell">
      <SectionSlug>Browser doorbell</SectionSlug>
      <p className="flex items-center gap-2 text-small font-semibold" aria-live="polite">
        {needsAttention ? <TriangleAlert className="size-4 text-attention" aria-hidden="true" /> :
          status.enabled ? <Check className="size-4 text-success" aria-hidden="true" /> :
          <Bell className="size-4 text-muted-foreground" aria-hidden="true" />}
        {needsAttention ? "Needs your attention" : status.enabled ? "Enabled" :
          status.status === "saved" ? "Session saved" : "Disconnected"}
      </p>
      <p className="text-small text-muted-foreground">
        Demarly can send “Check your Demarly inbox.” to {target}. Tasks and results still go through MCP.
      </p>
      {error ? <Notice tone="attention" live title="Browser doorbell">{error}</Notice> : null}
      {signIn ? (
        <>
          <p className="text-small text-muted-foreground">
            Sign in within five minutes. Open the intended private chat in the original tab, leave its composer
            empty, then return here to save.
          </p>
          <div className="flex flex-wrap gap-2">
            <Button
              render={<a href={signIn.live_view_url} target="_blank" rel="noopener noreferrer" referrerPolicy="no-referrer" />}
              nativeButton={false}
            >
              Open sign-in tab
            </Button>
            <Button pending={pending === "save"} disabled={pending !== null} onClick={() => void run("save", async () => {
              await api.post(`${path}/sign-ins/${signIn.id}/save`);
              setSignIn(null);
            })}>
              Save session
            </Button>
            <Button variant="ghost" pending={pending === "cancel"} disabled={pending !== null} onClick={() => void run("cancel", async () => {
              await api.del(`${path}/sign-ins/${signIn.id}`);
              setSignIn(null);
            })}>
              Cancel sign-in
            </Button>
          </div>
        </>
      ) : (
        <div className="flex flex-wrap gap-2">
          <Button pending={pending === "start"} disabled={pending !== null} onClick={() => void run("start", async () => {
            setSignIn(await api.post<SignIn>(`${path}/sign-ins`));
          })}>
            {status.status === "disconnected" ? "Start sign-in" : "Sign in again"}
          </Button>
          {status.status === "saved" && !status.enabled ? (
            <Button pending={pending === "test"} disabled={pending !== null} onClick={() => void run("test", async () => {
              await api.post(`${path}/test-and-enable`);
            })}>
              Send test nudge and enable
            </Button>
          ) : null}
          {status.status !== "disconnected" ? (
            <Button variant="ghost" pending={pending === "disconnect"} disabled={pending !== null} onClick={() => void run("disconnect", async () => {
              await api.del(`${path}/session`);
            })}>
              Disconnect browser
            </Button>
          ) : null}
        </div>
      )}
    </section>
  );
}
