"use client";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { useToast } from "@/components/ui/toast";
import type { AdapterType } from "@/features/agents/types";

import { handoffsApi } from "./api";
import { refreshHandoffs } from "./hooks";
import { STOP_NOTE, allowedActions, canWithdrawFromInbox, type StopCapability } from "./logic";
import type { Handoff } from "./types";

/**
 * Stop, honestly. When the agent's adapter cannot cancel, the dialog says that Stop only asks and
 * the handoff shows "Stop requested..." until the agent confirms or goes quiet.
 */
export function StopButton({
  handoff,
  caps,
  adapterType,
  onChanged,
  label = "Stop",
}: {
  handoff: Handoff;
  caps?: StopCapability | null;
  adapterType?: AdapterType;
  onChanged?: (next: Handoff) => void;
  label?: string;
}) {
  const [open, setOpen] = useState(false);
  const { toast } = useToast();
  const actions = allowedActions(handoff, caps);
  const withdraw = canWithdrawFromInbox(handoff, adapterType);
  if (!actions.stop) return null;
  return (
    <>
      <Button variant="danger-ghost" size="sm" onClick={() => setOpen(true)}>
        {label}
      </Button>
      <ConfirmDialog
        open={open}
        onOpenChange={setOpen}
        title={`Stop ${handoff.display_id}?`}
        description={
          withdraw
            ? "Demarly will withdraw this handoff from the agent's inbox."
            : actions.stopIsBestEffort
              ? "Demarly will record the stop request. The agent may still be working in its own app."
              : "The agent is asked to stop and confirms when it has. Work already done stays in the record."
        }
        confirmLabel={withdraw ? "Withdraw handoff" : actions.stopIsBestEffort ? "Request stop" : "Stop handoff"}
        destructive
        onConfirm={async () => {
          try {
            const next = await handoffsApi.cancel(handoff.id);
            onChanged?.(next);
            await refreshHandoffs();
            toast({ title: next.state === "stop_requested" ? STOP_NOTE : `${handoff.display_id} stopped`, tone: "neutral" });
          } catch (err) {
            throw new Error(err instanceof Error ? err.message : "The stop request did not go through.");
          }
        }}
      />
    </>
  );
}

/** The honest sentence under a handoff whose stop was requested. */
export function StopNote({ handoff }: { handoff: Pick<Handoff, "state"> }) {
  if (handoff.state !== "stop_requested") return null;
  return <p className="text-small text-muted-foreground">{STOP_NOTE}</p>;
}
