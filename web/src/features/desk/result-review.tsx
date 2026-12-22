"use client";

import Link from "@/lib/workspace";
import { useRef, useState } from "react";

import { Button, buttonVariants } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Textarea } from "@/components/ui/textarea";
import { AgentLogo } from "@/features/agents/agent-logo";
import { WHERE_SHORT } from "@/features/agents/contract";
import { isManaged, managedPill } from "@/features/agents/managed-model";
import type { Agent } from "@/features/agents/types";
import { errorText } from "@/features/handoffs/load-error";

import type { Entry, ReviewRequest } from "./types";

export function ResultReview({ source, agents, retry, onClose, onSend }: {
  source: Entry;
  agents: Agent[];
  retry?: ReviewRequest | null;
  onClose: () => void;
  onSend: (request: ReviewRequest) => Promise<void>;
}) {
  const choices = agents.filter((a) =>
    a.id !== source.author_id && !a.is_orchestrator && !a.paused_at &&
    ["ready", "working", "needs_you"].includes(a.status) && !(isManaged(a) && managedPill(a.managed)),
  );
  const author = agents.find((a) => a.id === source.author_id);
  const [selected, select] = useState(retry?.agent_id ?? "");
  const [text, setText] = useState(retry?.text ?? "");
  const [includeBrief, setIncludeBrief] = useState(retry?.include_brief ?? false);
  const brief = source.data.handoff?.brief ?? "";
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const previous = useRef<ReviewRequest | null>(retry ?? null);
  const reviewer = choices.find((a) => a.id === selected);
  const excerpt = Array.from(source.body).length > 8000;
  const submit = async () => {
    if (busy || !reviewer || !text.trim()) return;
    setBusy(true);
    setError(null);
    try {
      // Reuse the same request after a lost response. Edits start a different review.
      if (!previous.current || previous.current.agent_id !== reviewer.id ||
          previous.current.include_brief !== includeBrief || previous.current.text !== text.trim()) {
        previous.current = {
          request_id: crypto.randomUUID(),
          result_id: source.id,
          include_brief: includeBrief,
          agent_id: reviewer.id,
          text: text.trim(),
        };
      }
      await onSend(previous.current);
      onClose();
    } catch (err) {
      setError(errorText(err));
      setBusy(false);
    }
  };

  return (
    <Dialog open onOpenChange={(open) => { if (!open && !busy) onClose(); }}>
      <DialogContent showClose={!busy} className="gap-3 p-4 sm:gap-4 sm:p-6">
        <DialogHeader>
          <DialogTitle>Ask another agent</DialogTitle>
          <DialogDescription>
            Share {excerpt ? "the first 8,000 characters of this result" : "this result"} with one agent.
            Their reply stays in this thread.
          </DialogDescription>
        </DialogHeader>
        <div className="flex min-w-0 items-center gap-3 rounded-lg border border-rule bg-surface-muted p-3">
          {author ? <AgentLogo {...author} size={36} /> : null}
          <div className="min-w-0">
            <p className="truncate text-small font-semibold">{source.data.handoff?.agent_name || author?.name || "Agent"}’s result</p>
            <p className="line-clamp-1 text-small break-words text-muted-foreground sm:line-clamp-2">{source.body.replaceAll("**", "")}</p>
          </div>
        </div>
        {choices.length ? (
          <form className="flex min-w-0 flex-col gap-3 sm:gap-4" onSubmit={(event) => { event.preventDefault(); void submit(); }}>
            <fieldset disabled={busy} className="min-w-0">
              <legend className="mb-1 text-small font-semibold">Who should review it?</legend>
              <div className="grid max-h-36 gap-1.5 overflow-y-auto p-1 sm:max-h-48 sm:grid-cols-2">
                {choices.map((agent) => (
                  <label key={agent.id} className="flex min-w-0 cursor-pointer items-center gap-2 rounded-lg border border-rule p-2 hover:bg-hover has-checked:border-accent has-checked:bg-selected has-focus-visible:outline-2 has-focus-visible:outline-ring">
                    <input className="shrink-0 accent-accent" type="radio" name="reviewer" value={agent.id}
                      checked={agent.id === selected} onChange={() => { select(agent.id); setError(null); }} />
                    <AgentLogo {...agent} size={32} />
                    <span className="min-w-0">
                      <span className="block truncate text-small font-semibold" title={agent.name}>{agent.name}</span>
                      <span className="block truncate text-caption text-muted-foreground">{agent.title || WHERE_SHORT[agent.where]}</span>
                    </span>
                  </label>
                ))}
              </div>
            </fieldset>
            <label className="grid gap-1.5 text-small font-semibold">
              What should they check?
              <Textarea rows={2} maxRows={5} maxLength={4000} required disabled={busy} className="font-normal"
                placeholder="Check the figures and explain any discrepancies."
                value={text} onChange={(event) => { setText(event.target.value); setError(null); }} />
            </label>
            {brief ? (
              <div>
                <label className="flex min-h-7 items-center gap-2 text-small">
                  <Checkbox checked={includeBrief} onCheckedChange={setIncludeBrief} disabled={busy} />
                  {Array.from(brief).length > 2000 ? "Include the first 2,000 characters of the original task" : "Include the original task"}
                </label>
                {includeBrief ? (
                  <p className="mt-1 max-h-24 overflow-auto rounded-md bg-surface-muted p-2 text-small break-words whitespace-pre-wrap text-muted-foreground">
                    {Array.from(brief).slice(0, 2000).join("")}
                  </p>
                ) : null}
              </div>
            ) : null}
            {reviewer?.delivery_mode === "checks_when_asked" ? (
              <p className="text-small text-muted-foreground">{reviewer.name} will pick this up when you ask them to check Demarly.</p>
            ) : null}
            {error ? <p role="alert" className="text-small text-danger">{error}</p> : null}
            <DialogFooter className="mt-0 flex-row items-center justify-end">
              <Button type="button" variant="ghost" disabled={busy} onClick={onClose}>Cancel</Button>
              <Button type="submit" variant="primary" pending={busy} disabled={!reviewer || !text.trim()}>Send for review</Button>
            </DialogFooter>
          </form>
        ) : (
          <div className="flex flex-col items-start gap-3">
            <p className="text-small text-muted-foreground">No other agent is available. Connect or resume another agent to request a review.</p>
            <Link href="/agents" className={buttonVariants({ variant: "secondary" })}>View agents</Link>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
