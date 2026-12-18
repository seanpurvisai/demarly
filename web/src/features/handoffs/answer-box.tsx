"use client";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Notice } from "@/components/ui/notice";
import { Textarea } from "@/components/ui/textarea";

import { handoffsApi } from "./api";
import { refreshHandoffs } from "./hooks";
import { errorText } from "./load-error";
import type { Handoff } from "./types";

/** Reply box for a question or a follow-up. `mode` picks the route and the words. */
export function ReplyBox({
  handoff,
  mode,
  primary = false,
  onSent,
  compact = false,
}: {
  handoff: Handoff;
  mode: "answer" | "follow-up";
  primary?: boolean;
  onSent?: (next: Handoff) => void;
  compact?: boolean;
}) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const label = mode === "answer" ? "Answer" : "Follow-up";

  const send = async () => {
    const body = text.trim();
    if (!body || busy) return;
    setBusy(true);
    setError(null);
    try {
      const next = mode === "answer" ? await handoffsApi.answer(handoff.id, body) : await handoffsApi.followUp(handoff.id, body);
      setText("");
      onSent?.(next);
      await refreshHandoffs();
    } catch (err) {
      setError(errorText(err, "Your message did not go through. Nothing was sent."));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form
      className="flex flex-col gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        void send();
      }}
    >
      <label className="text-small font-semibold" htmlFor={`reply-${handoff.id}-${mode}`}>
        {mode === "answer" ? `Your answer to ${handoff.agent_name ?? "the agent"}` : `Follow up with ${handoff.agent_name ?? "the agent"}`}
      </label>
      <Textarea
        id={`reply-${handoff.id}-${mode}`}
        value={text}
        rows={compact ? 2 : 3}
        maxRows={8}
        maxLength={20000}
        placeholder={mode === "answer" ? "Type the answer" : "Add to the brief, or ask for a change"}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault();
            void send();
          }
        }}
      />
      {error ? (
        <Notice tone="danger" live title={`${label} not sent`}>
          {error}
        </Notice>
      ) : null}
      <div className="flex items-center gap-3">
        <Button type="submit" variant={primary ? "primary" : "secondary"} size="sm" pending={busy} disabled={!text.trim()}>
          {mode === "answer" ? "Send answer" : "Send follow-up"}
        </Button>
        <span className="text-caption text-muted-foreground">Enter sends. Shift and Enter adds a line.</span>
      </div>
    </form>
  );
}
