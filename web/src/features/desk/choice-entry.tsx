"use client";
// "Who should take this?": the router was not sure, so the candidates are rows the user picks from.
import { Check, Users } from "lucide-react";
import Link from "@/lib/workspace";
import { useState } from "react";

import { Notice } from "@/components/ui/notice";
import { StatusPill } from "@/components/ui/status-pill";
import { AgentLogo } from "@/features/agents/agent-logo";
import { useAgentIndex } from "@/features/handoffs/agent-info";
import { WHERE_SHORT } from "@/features/agents/contract";
import type { Where } from "@/features/agents/types";
import { isApiError } from "@/lib/api";
import { ORCHESTRATOR_NAME } from "@/lib/brand";
import { cn } from "@/lib/utils";

import { orchestratorApi } from "./api";
import type { ChoiceCandidate, Entry } from "./types";

/** Who was chosen. The API puts `resolved: true` beside `agent_id` and `handoff_id`; an object or a bare id also work. */
export function resolvedChoice(entry: Pick<Entry, "data">): { agentId: string | null; name: string | null; handoffId: string | null } | null {
  const d = entry.data;
  const r = d.resolved;
  if (!r) return null;
  const candidates = d.candidates ?? [];
  const obj = r && typeof r === "object" ? (r as Record<string, unknown>) : {};
  const str = (v: unknown) => (typeof v === "string" && v ? v : null);
  const agentId = str(obj.agent_id) ?? (typeof r === "string" ? r : null) ?? str(d.agent_id);
  const name = str(obj.agent_name) ?? candidates.find((x) => x.agent_id === agentId)?.name ?? null;
  const handoffId = str(obj.handoff_id) ?? str(d.handoff_id) ?? d.handoff?.public_id ?? null;
  return { agentId, name, handoffId };
}

function whereLine(c: ChoiceCandidate): string {
  const where = c.where ? (WHERE_SHORT[c.where as Where] ?? c.where) : "";
  return [c.title, where].filter(Boolean).join(" · ");
}

function matchLabel(score: number | null | undefined): string | null {
  if (typeof score !== "number" || !Number.isFinite(score) || score < 0) return null;
  return score <= 1 ? `${Math.round(score * 100)}% match` : null;
}

export function ChoiceEntry({ entry }: { entry: Entry }) {
  const agents = useAgentIndex();
  const [busy, setBusy] = useState<string | null>(null);
  const [picked, setPicked] = useState<{ id: string; name: string; handoffId: string | null } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const candidates: ChoiceCandidate[] = [...(entry.data.candidates ?? [])];
  if (entry.data.offer_all_agents) {
    const all = { agent_id: "all", name: "All agents", reason: "Send a separate handoff to each connected, unpaused agent." };
    if (entry.data.suggest_all_agents) candidates.unshift(all);
    else candidates.push(all);
  }
  const stored = resolvedChoice(entry);
  const done = picked ?? (stored ? { id: stored.agentId ?? "", name: stored.name ?? "an agent", handoffId: stored.handoffId } : null);

  const choose = async (c: ChoiceCandidate) => {
    if (busy || done) return;
    setBusy(c.agent_id);
    setError(null);
    try {
      const { handoff } = await orchestratorApi.choose(entry.id, c.agent_id);
      setPicked({ id: c.agent_id, name: c.name, handoffId: handoff?.public_id ?? null });
    } catch (err) {
      if (isApiError(err) && err.status === 404) setError(`${ORCHESTRATOR_NAME}'s router is not installed on this API, so a choice cannot be recorded. Start a message with @agent-name to hand work off.`);
      else if (isApiError(err) && err.code === "choice_resolved") setError("This was already decided. The thread is refreshing.");
      else setError(err instanceof Error ? err.message : "The choice did not go through. Nothing was sent.");
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="flex flex-col gap-3">
      <p className="text-body font-semibold">{entry.body || "Which agent should take this?"}</p>
      {entry.data.brief ? (
        <p className="rounded-md bg-surface-muted px-3 py-2 text-small break-words whitespace-pre-wrap text-muted-foreground">
          <span className="font-medium text-foreground">Brief </span>
          {entry.data.brief}
        </p>
      ) : null}
      {done ? (
        <p className="text-small" role="status">
          <span className="font-semibold">{done.name}</span> selected.{" "}
          {done.handoffId ? (
            <Link href={`/handoffs/${done.handoffId}`} className="text-accent underline underline-offset-4">
              Open the handoff
            </Link>
          ) : (
            done.id === "all" ? "See their handoffs below." : "The handoff is in the thread."
          )}
        </p>
      ) : null}
      {candidates.length ? (
        <ul className="grid gap-2 sm:grid-cols-2" aria-label="Candidates">
          {candidates.map((c) => {
            const a = agents.get(c.agent_id);
            const all = c.agent_id === "all";
            const suggested = all && entry.data.suggest_all_agents && !done;
            const chosen = done?.id === c.agent_id;
            const unavailable = a?.status === "paused" || a?.status === "offline";
            const match = matchLabel(c.score);
            return (
              <li key={c.agent_id} className="min-w-0">
                <button
                  type="button"
                  disabled={!!done || !!busy}
                  aria-pressed={chosen}
                  onClick={() => void choose(c)}
                  className={cn(
                    "press flex h-full w-full flex-col gap-2 rounded-sm border border-rule bg-surface p-3 text-left transition-colors",
                    "hover:border-control hover:bg-raised disabled:cursor-default disabled:hover:border-rule disabled:hover:bg-surface pointer-coarse:min-h-11",
                    chosen && "border-accent bg-selected disabled:hover:border-accent disabled:hover:bg-selected",
                    done && !chosen && "opacity-60",
                    suggested && "border-accent",
                  )}
                >
                  <span className="flex w-full items-center gap-3">
                    {all ? <Users className="size-8 p-1.5 text-muted-foreground" aria-hidden="true" /> :
                      a ? <AgentLogo {...a} size={32} /> : <AgentLogo product="custom" size={32} />}
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-small font-semibold">{c.name}</span>
                      {whereLine(c) ? <span className="block truncate text-caption text-muted-foreground">{whereLine(c)}</span> : null}
                    </span>
                    {chosen ? (
                      <span className="inline-flex items-center gap-1 text-caption font-semibold text-accent">
                        <Check className="size-3.5" aria-hidden="true" /> Chosen
                      </span>
                    ) : busy === c.agent_id ? (
                      <span className="text-caption text-muted-foreground">Sending</span>
                    ) : suggested ? (
                      <span className="text-caption text-accent">Suggested</span>
                    ) : match ? (
                      <span className="tabular text-caption text-subtle-foreground">{match}</span>
                    ) : null}
                  </span>
                  {unavailable && a ? <StatusPill status={a.status} variant="plain" /> : null}
                  {c.reason ? <span className="text-small text-muted-foreground">{c.reason}</span> : null}
                </button>
              </li>
            );
          })}
        </ul>
      ) : (
        <p className="text-small text-muted-foreground">No agent matched. Start a message with @agent-name to pick one yourself.</p>
      )}
      {error ? (
        <Notice tone="danger" live title="Could not send it">
          {error}
        </Notice>
      ) : null}
    </div>
  );
}
